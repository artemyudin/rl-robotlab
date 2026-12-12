using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

/// <summary>
/// Opens the hand-built W-course and, when the editor was started with
/// -batchmode, writes a top-down screenshot.
///
///   Unity -projectPath unity6.6 -executeMethod OpenWCourseScene.Open
/// </summary>
public static class OpenWCourseScene
{
    private const string ScenePath = "Assets/Scenes/w-course-jetracer.unity";
    private static int _frameTries;

    public static void Open()
    {
        EditorSceneManager.OpenScene(ScenePath, OpenSceneMode.Single);
        Debug.Log("[OpenWCourseScene] Opened " + ScenePath + " batchmode=" + Application.isBatchMode);
        if (Application.isBatchMode)
        {
            CaptureTopDown();
            EditorApplication.Exit(0);
            return;
        }

        _frameTries = 0;
        EditorApplication.delayCall += FrameTrack;
    }

    private static void FrameTrack()
    {
        _frameTries++;
        var view = SceneView.lastActiveSceneView;
        var renderers = Object.FindObjectsByType<Renderer>(FindObjectsSortMode.None);
        if ((view == null || renderers.Length == 0) && _frameTries < 40)
        {
            EditorApplication.delayCall += FrameTrack;
            return;
        }

        if (view == null || renderers.Length == 0)
        {
            Debug.LogWarning("[OpenWCourseScene] Scene is open; scene view was not ready to frame.");
            return;
        }

        var bounds = renderers[0].bounds;
        for (int i = 1; i < renderers.Length; i++)
            bounds.Encapsulate(renderers[i].bounds);
        view.Frame(bounds, false);
        view.Repaint();
        Debug.Log("[OpenWCourseScene] Framed " + ScenePath + " center " + bounds.center + " size " + bounds.size);
    }

    private static void CaptureTopDown()
    {
        var renderers = Object.FindObjectsByType<Renderer>(FindObjectsSortMode.None);
        var bounds = new Bounds(Vector3.zero, new Vector3(20f, 2f, 40f));
        if (renderers.Length > 0)
        {
            bounds = renderers[0].bounds;
            for (int i = 1; i < renderers.Length; i++)
                bounds.Encapsulate(renderers[i].bounds);
        }

        var camGo = new GameObject("WCourseShotCam");
        var cam = camGo.AddComponent<Camera>();
        cam.clearFlags = CameraClearFlags.SolidColor;
        cam.backgroundColor = new Color(0.12f, 0.13f, 0.15f);
        cam.orthographic = true;
        float aspect = 16f / 9f;
        cam.orthographicSize = Mathf.Max(bounds.extents.z, bounds.extents.x / aspect) * 1.12f;
        cam.nearClipPlane = 0.1f;
        cam.farClipPlane = 500f;
        camGo.transform.position = new Vector3(bounds.center.x, bounds.max.y + 40f, bounds.center.z);
        camGo.transform.rotation = Quaternion.Euler(90f, 0f, 0f);

        const int width = 1920;
        const int height = 1080;
        var rt = new RenderTexture(width, height, 24);
        cam.targetTexture = rt;
        cam.Render();
        RenderTexture.active = rt;
        var tex = new Texture2D(width, height, TextureFormat.RGB24, false);
        tex.ReadPixels(new Rect(0, 0, width, height), 0, 0);
        tex.Apply();
        cam.targetTexture = null;
        RenderTexture.active = null;
        Object.DestroyImmediate(rt);
        Object.DestroyImmediate(camGo);

        string dir = Path.GetFullPath(Path.Combine(Application.dataPath, "..", "Builds", "previews"));
        Directory.CreateDirectory(dir);
        string path = Path.Combine(dir, "w-course-jetracer-top.png");
        File.WriteAllBytes(path, tex.EncodeToPNG());
        Object.DestroyImmediate(tex);
        Debug.Log("[OpenWCourseScene] Wrote " + path);
    }
}
