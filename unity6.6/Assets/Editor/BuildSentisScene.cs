using System;
using System.IO;
using System.Text;
using Unity.InferenceEngine;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

/// <summary>
/// Clones a gym scene, removes its ROS node, and adds <see cref="SentisCarDriver"/>.
///
///   Unity -batchmode -nographics -quit -projectPath unity6.6 -executeMethod BuildSentisScene.Run -logFile Logs/sentis-scene.log
///
/// Env: SENTIS_SOURCE_SCENE, SENTIS_DEST_SCENE, SENTIS_ONNX, SENTIS_MIN_WHEEL_VEL, SENTIS_POLICY_NOTE, SENTIS_OVERWRITE=1.
/// Writes Logs/sentis-scene-steps.log.
/// </summary>
public static class BuildSentisScene
{
    const string DefaultSource = "Assets/Scenes/real2sim-home-track-mujoco.unity";
    const string DefaultDest = "Assets/Scenes/real2sim-home-track-mujoco-sentis.unity";

    public static void Run()
    {
        var log = new StringBuilder();
        var project = Path.GetFullPath(Path.Combine(Application.dataPath, ".."));
        var logPath = Path.Combine(project, "Logs", "sentis-scene-steps.log");
        void Step(string line)
        {
            var row = DateTime.UtcNow.ToString("o") + "  " + line;
            log.AppendLine(row);
            Debug.Log("[SentisScene] " + line);
        }

        try
        {
            var source = Env("SENTIS_SOURCE_SCENE", DefaultSource);
            var dest = Env("SENTIS_DEST_SCENE", DefaultDest);
            if (!dest.EndsWith("-sentis.unity", StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("Destination scene file must end with -sentis.unity so RosBootstrap leaves ROS uncreated.");
            if (string.Equals(Path.GetFullPath(source), Path.GetFullPath(dest), StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("Refusing to overwrite the source scene.");
            if (!File.Exists(source))
                throw new FileNotFoundException("Source scene missing.", source);

            var overwrite = Env("SENTIS_OVERWRITE", "0") == "1";
            if (File.Exists(dest) && !overwrite)
                throw new InvalidOperationException($"Destination already exists ({dest}). Set SENTIS_OVERWRITE=1 to replace it.");

            Step("open " + source);
            var scene = EditorSceneManager.OpenScene(source, OpenSceneMode.Single);
            Step("save copy " + dest + " (source file left as it was)");
            if (!EditorSceneManager.SaveScene(scene, dest, false))
                throw new InvalidOperationException("SaveScene failed for " + dest);

            int stripped = 0;
            foreach (var sim in UnityEngine.Object.FindObjectsByType<SimController>(FindObjectsInactive.Include, FindObjectsSortMode.None))
            {
                Step("strip ROS SimController on " + sim.gameObject.name);
                UnityEngine.Object.DestroyImmediate(sim.gameObject);
                stripped++;
            }
            foreach (var ros in UnityEngine.Object.FindObjectsByType<ROSConnection>(FindObjectsInactive.Include, FindObjectsSortMode.None))
            {
                Step("strip ROSConnection on " + ros.gameObject.name);
                UnityEngine.Object.DestroyImmediate(ros.gameObject);
                stripped++;
            }
            if (stripped == 0)
                Step("no SimController or ROSConnection in the open scene");
            else
                Step("stripped " + stripped + " ROS object(s)");

            bool wcourse = dest.IndexOf("w-course", StringComparison.OrdinalIgnoreCase) >= 0;
            var car = UnityEngine.Object.FindFirstObjectByType<MuJoCoCarDriver>();
            if (car == null)
            {
                Step("source has no MuJoCo car; import JetRacer MJCF at 1 Unity unit per metre");
                car = JetRacerWCourseMuJoCoSetup.EnsureCarInOpenScene(1f, placeOnKit: !wcourse);
            }
            if (wcourse)
            {
                foreach (var line in WCourseGymSetup.Install(car))
                    Step(line);
            }
            var driver = car.GetComponent<SentisCarDriver>();
            if (driver == null) driver = car.gameObject.AddComponent<SentisCarDriver>();
            if (float.TryParse(Env("SENTIS_MIN_WHEEL_VEL", "-10"), out var minVel))
                driver.minReverseWheelVel = minVel;
            driver.policyNote = Env("SENTIS_POLICY_NOTE", "");
            Step($"add SentisCarDriver on {car.gameObject.name} minReverseWheelVel={driver.minReverseWheelVel}");
            AttachViewerCameras(Step);
            foreach (var line in WCourseGymSetup.ConfirmViewer(car))
                Step(line);

            var onnxSrc = Environment.GetEnvironmentVariable("SENTIS_ONNX");
            var onnxDest = Path.Combine(Application.dataPath, "StreamingAssets", "policy.onnx");
            Directory.CreateDirectory(Path.GetDirectoryName(onnxDest));
            if (!string.IsNullOrEmpty(onnxSrc))
            {
                if (!File.Exists(onnxSrc))
                    throw new FileNotFoundException("SENTIS_ONNX does not exist.", onnxSrc);
                if (Path.GetFullPath(onnxSrc) != Path.GetFullPath(onnxDest))
                    File.Copy(onnxSrc, onnxDest, true);
                Step("export onnx " + onnxSrc + " -> " + onnxDest + " (" + new FileInfo(onnxDest).Length + " bytes)");
            }
            else if (File.Exists(onnxDest))
            {
                Step("keep existing " + onnxDest + " (" + new FileInfo(onnxDest).Length + " bytes)");
            }
            else
            {
                throw new FileNotFoundException("No policy.onnx and SENTIS_ONNX is unset.", onnxDest);
            }

            AssetDatabase.Refresh();
            var model = OnnxPolicyEditor.ImportFile(onnxDest);
            var sentisPath = Path.Combine(Application.dataPath, "StreamingAssets", "policy.sentis");
            ModelWriter.Save(sentisPath, model);
            Step("write player graph " + sentisPath + " (" + new FileInfo(sentisPath).Length + " bytes)");

            EditorSceneManager.MarkSceneDirty(scene);
            if (!EditorSceneManager.SaveScene(scene))
                throw new InvalidOperationException("Saving the Sentis scene failed.");
            AssetDatabase.SaveAssets();
            Step("saved " + scene.path);

            using (var policy = OnnxPolicy.Open(onnxDest))
            {
                var actions = policy.Evaluate(new float[OnnxPolicy.ObsDim]);
                Step($"bind {policy.Path} input {policy.InputName} [{string.Join("x", policy.InputShape)}] -> {policy.OutputName} [{string.Join("x", policy.OutputShape)}] zero-obs {actions[0]}, {actions[1]}");
            }

            Step("done");
            WriteLog(logPath, log);
            EditorApplication.Exit(0);
        }
        catch (Exception e)
        {
            Step("FAILED " + e.GetType().Name + ": " + e.Message);
            Debug.LogError("[SentisScene] " + e);
            WriteLog(logPath, log);
            EditorApplication.Exit(1);
        }
    }

    static void AttachViewerCameras(Action<string> step)
    {
        if (UnityEngine.Object.FindFirstObjectByType<CameraViewSwitcher>() == null)
        {
            var host = UnityEngine.Object.FindFirstObjectByType<SentisCarDriver>();
            if (host != null) host.gameObject.AddComponent<CameraViewSwitcher>();
            step("attach CameraViewSwitcher (P toggles the on-car camera)");
        }
        else
        {
            step("CameraViewSwitcher already in the scene");
        }

        if (UnityEngine.Object.FindFirstObjectByType<HudOverlay>() == null)
        {
            var host = UnityEngine.Object.FindFirstObjectByType<SentisCarDriver>();
            if (host != null) host.gameObject.AddComponent<HudOverlay>();
            step("attach HudOverlay (top-centre speed in m/s, H toggles)");
        }
        else
        {
            step("HudOverlay already in the scene");
        }

        var camGo = GameObject.Find("Main Camera");
        if (camGo == null || camGo.GetComponent<Camera>() == null)
        {
            step("no Main Camera; OverheadCameraFit not attached");
            return;
        }
        if (camGo.GetComponent<OverheadCameraFit>() == null)
        {
            var fit = camGo.AddComponent<OverheadCameraFit>();
            var course = UnityEngine.Object.FindFirstObjectByType<Real2SimCourse>();
            if (course != null && course.scale < 5f)
                fit.minHeight = 2f;
            step("attach OverheadCameraFit on Main Camera (wheel zoom, right-drag orbit, middle-click reset)");
        }
        else
        {
            step("OverheadCameraFit already on Main Camera");
        }
    }

    static string Env(string key, string fallback)
    {
        var v = Environment.GetEnvironmentVariable(key);
        return string.IsNullOrWhiteSpace(v) ? fallback : v.Trim();
    }

    static void WriteLog(string path, StringBuilder log)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        File.WriteAllText(path, log.ToString());
    }
}
