using System;
using System.IO;
using Mujoco;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

/// <summary>
/// Builds a Unity MuJoCo W-course scene from w-course-jetracer + the exported
/// JetRacer MJCF (same car import path as <see cref="JetRacerMuJoCoSetup"/>).
/// Track walls stay TrackGenerator / kit meshes for viz; physics for the car
/// comes from MuJoCo. Full curb→MjGeom conversion is follow-on work — prefer
/// mjlab <c>Mjlab-WCourse-Flat-JetRacer</c> for Warp TRAIN.
/// </summary>
public static class JetRacerWCourseMuJoCoSetup
{
    private const string SourceScenePath = "Assets/Scenes/w-course-jetracer.unity";
    private const string TargetScenePath = "Assets/Scenes/w-course-jetracer-mujoco.unity";

    [MenuItem("Tools/JetRacer MuJoCo/Build W-Course Scene")]
    public static void BuildScene()
    {
        string exportXml = Path.Combine(Path.GetTempPath(), "jetracer_mjcf_export", "jetracer_mujoco.xml");
        if (!File.Exists(exportXml))
        {
            throw new FileNotFoundException(
                "Exported MJCF XML not found at " + exportXml +
                ". Export the JetRacer MJCF first (same path JetRacerMuJoCoSetup uses).");
        }

        var scene = EditorSceneManager.OpenScene(SourceScenePath, OpenSceneMode.Single);
        EditorSceneManager.SaveScene(scene, TargetScenePath);

        DestroyExisting("MjScene");
        DestroyExisting("JetRacerMuJoCoCar");
        DestroyExisting("JetRacerMuJoCoModel");
        foreach (var mj in UnityEngine.Object.FindObjectsByType<MjScene>(FindObjectsSortMode.None))
            UnityEngine.Object.DestroyImmediate(mj.gameObject);
        foreach (var gs in UnityEngine.Object.FindObjectsByType<MjGlobalSettings>(FindObjectsSortMode.None))
            UnityEngine.Object.DestroyImmediate(gs.gameObject);

        var mjSceneGo = new GameObject("MjScene");
        mjSceneGo.AddComponent<MjScene>();

        var importer = new MjImporterWithAssets();
        GameObject mjModelRoot = importer.ImportFile(exportXml);
        if (mjModelRoot == null)
            throw new InvalidOperationException("MjImporterWithAssets.ImportFile returned null.");
        mjModelRoot.name = "JetRacerMuJoCoModel";

        // W-course PhysX scenes are in ~17.6 sim-units/m. Place the SI MuJoCo
        // car at the Unity scale so it matches the existing track meshes.
        const float K = 17.6f;
        mjModelRoot.transform.localScale = Vector3.one * K;

        int carVisualLayer = LayerMask.NameToLayer("CarVisual");
        if (carVisualLayer < 0) carVisualLayer = 8;
        foreach (var rend in mjModelRoot.GetComponentsInChildren<MeshRenderer>(true))
        {
            if (rend.gameObject.name.Contains("collision"))
                rend.enabled = false;
            else
            {
                rend.gameObject.layer = carVisualLayer;
                rend.enabled = true;
            }
        }
        foreach (var cam in mjModelRoot.GetComponentsInChildren<Camera>(true))
            UnityEngine.Object.DestroyImmediate(cam);

        // Disable PhysX JetRacer prefab driving if present; MuJoCo car takes over.
        foreach (var cc in UnityEngine.Object.FindObjectsByType<CarController>(FindObjectsSortMode.None))
        {
            if (cc.GetComponent<MuJoCoCarDriver>() == null)
                cc.gameObject.SetActive(false);
        }

        var sim = UnityEngine.Object.FindFirstObjectByType<SimController>();
        var carGo = new GameObject("JetRacerMuJoCoCar");
        carGo.transform.position = new Vector3(0f, 0.6f, 0f);
        carGo.transform.rotation = Quaternion.identity;
        var mjDriver = carGo.AddComponent<MuJoCoCarDriver>();
        mjDriver.spawnHeight = 0.03375f * K;
        mjDriver.maxWheelVel = 50f;
        mjDriver.wheelFenceContactCountsAsCrash = false;
        if (sim != null)
            sim.mujocoCar = carGo;

        EditorSceneManager.MarkSceneDirty(scene);
        EditorSceneManager.SaveScene(scene, TargetScenePath);
        Debug.Log("[JetRacerWCourseMuJoCoSetup] Saved " + TargetScenePath +
                  ". Build a player from this scene for a Unity MuJoCo W-course gym. " +
                  "TRAIN on mjlab Mjlab-WCourse-Flat-JetRacer for Warp.");
    }

    /// <summary>
    /// Drop the exported JetRacer into the scene that is already open.
    /// Kit W-course scenes are about 17.6 Unity units per metre; pass that
    /// scale so the SI MuJoCo car matches the track meshes. Returns the driver.
    /// </summary>
    public static MuJoCoCarDriver EnsureCarInOpenScene(float unityUnitsPerMetre, bool placeOnKit = true)
    {
        var existing = UnityEngine.Object.FindFirstObjectByType<MuJoCoCarDriver>();
        if (existing != null) return existing;

        string exportXml = Path.Combine(Path.GetTempPath(), "jetracer_mjcf_export", "jetracer_mujoco.xml");
        if (!File.Exists(exportXml))
        {
            throw new FileNotFoundException(
                "Exported MJCF XML not found at " + exportXml +
                ". Export the JetRacer MJCF first (same path JetRacerMuJoCoSetup uses).");
        }

        if (UnityEngine.Object.FindFirstObjectByType<MjScene>() == null)
        {
            var mjSceneGo = new GameObject("MjScene");
            mjSceneGo.AddComponent<MjScene>();
        }

        var importer = new MjImporterWithAssets();
        GameObject mjModelRoot = importer.ImportFile(exportXml);
        if (mjModelRoot == null)
            throw new InvalidOperationException("MjImporterWithAssets.ImportFile returned null.");
        mjModelRoot.name = "JetRacerMuJoCoModel";
        mjModelRoot.transform.localScale = Vector3.one * unityUnitsPerMetre;

        int carVisualLayer = LayerMask.NameToLayer("CarVisual");
        if (carVisualLayer < 0) carVisualLayer = 8;
        foreach (var rend in mjModelRoot.GetComponentsInChildren<MeshRenderer>(true))
        {
            if (rend.gameObject.name.Contains("collision"))
                rend.enabled = false;
            else
            {
                rend.gameObject.layer = carVisualLayer;
                rend.enabled = true;
            }
        }
        foreach (var cam in mjModelRoot.GetComponentsInChildren<Camera>(true))
            UnityEngine.Object.DestroyImmediate(cam);

        foreach (var cc in UnityEngine.Object.FindObjectsByType<CarController>(FindObjectsInactive.Include, FindObjectsSortMode.None))
        {
            if (cc.GetComponent<MuJoCoCarDriver>() == null)
                cc.gameObject.SetActive(false);
        }

        var carGo = new GameObject("JetRacerMuJoCoCar");
        var mjDriver = carGo.AddComponent<MuJoCoCarDriver>();
        mjDriver.spawnHeight = 0.03375f * unityUnitsPerMetre;
        mjDriver.maxWheelVel = 50f;
        mjDriver.wheelFenceContactCountsAsCrash = false;
        FinishLikeHomeTrack(mjDriver, unityUnitsPerMetre);
        if (placeOnKit)
        {
            PlaceOnTrack(mjDriver);
            EnsureMuJoCoFloor();
        }
        return mjDriver;
    }

    /// <summary>
    /// Same rig as <see cref="JetRacerMuJoCoSetup.BuildScene"/>: kinematic body,
    /// goal trigger, ray origin, CSI camera, and a wired MuJoCo driver.
    /// </summary>
    public static void FinishLikeHomeTrack(MuJoCoCarDriver mjDriver, float unityUnitsPerMetre)
    {
        var carGo = mjDriver.gameObject;
        carGo.layer = 2;
        carGo.transform.localScale = Vector3.one * unityUnitsPerMetre;

        var rb = carGo.GetComponent<Rigidbody>();
        if (rb == null) rb = carGo.AddComponent<Rigidbody>();
        rb.isKinematic = true;
        rb.useGravity = false;

        var trigBox = carGo.GetComponent<BoxCollider>();
        if (trigBox == null) trigBox = carGo.AddComponent<BoxCollider>();
        trigBox.isTrigger = true;
        trigBox.size = new Vector3(0.195f, 0.148f, 0.243f);
        trigBox.center = new Vector3(0f, 0.042f, 0.075f);

        var rayOrigin = carGo.transform.Find("RaycastOrigin");
        if (rayOrigin == null)
        {
            var rayOriginGo = new GameObject("RaycastOrigin");
            rayOriginGo.transform.SetParent(carGo.transform, false);
            rayOriginGo.transform.localPosition = new Vector3(0f, 0.10585f, 0.09622f);
            rayOrigin = rayOriginGo.transform;
        }

        if (carGo.transform.Find("JetRacerCsiCamera") == null)
        {
            int carVisualLayer = LayerMask.NameToLayer("CarVisual");
            if (carVisualLayer < 0) carVisualLayer = 8;
            var csiGo = new GameObject("JetRacerCsiCamera");
            csiGo.transform.SetParent(carGo.transform, false);
            csiGo.transform.localPosition = new Vector3(0f, 0.07625f, 0.1701f);
            csiGo.transform.localRotation = Quaternion.Euler(9.8f, 0f, 0f);
            var csiCam = csiGo.AddComponent<Camera>();
            csiCam.nearClipPlane = 0.02f;
            csiCam.farClipPlane = 200f;
            csiCam.fieldOfView = 48.5f;
            csiCam.allowHDR = false;
            csiCam.allowMSAA = false;
            csiCam.cullingMask = ~(1 << carVisualLayer);
            const string csiRtGuid = "ce046049c1c54d34fa09a8c4d7ba5410";
            string rtPath = AssetDatabase.GUIDToAssetPath(csiRtGuid);
            if (!string.IsNullOrEmpty(rtPath))
                csiCam.targetTexture = AssetDatabase.LoadAssetAtPath<RenderTexture>(rtPath);
            csiGo.AddComponent<JetRacerCsiIntrinsics>();
        }

        mjDriver.AutoWireIfNeeded();
        mjDriver.spawnHeight = 0.03375f * unityUnitsPerMetre;

        var cc = carGo.GetComponent<CarController>();
        if (cc == null) cc = carGo.AddComponent<CarController>();
        cc.maxMotorTorque = 1f;
        cc.maxSteeringAngle = 17f;
        cc.rayCastEnabled = true;
        cc.showRaycastGizmos = false;
        cc.layerMask = 1;
        cc.raycastOrigin = rayOrigin;
        cc.sphereCastRadius = 0.0085f;
        cc.raycastDistance = 10f;
        cc.customRayLineWidth = 0.006f;
        cc.goalMarkerScale = 0.12f;
        cc.rb = rb;
        if (cc.spherePrefab == null)
        {
            const string sphereGuid = "db5833446367a5f46b26f99298e414a9";
            string spherePath = AssetDatabase.GUIDToAssetPath(sphereGuid);
            if (!string.IsNullOrEmpty(spherePath))
                cc.spherePrefab = AssetDatabase.LoadAssetAtPath<GameObject>(spherePath);
        }
    }

    public static string PlaceOnTrack(MuJoCoCarDriver mjDriver)
    {
        // Same pose as SimController's PhysX branch: goal world position
        // (keep its y), face the next goal, then 4 units forward.
        if (!MuJoCoCarDriver.TryPhysXCourseSpawn(0, out var pos, out var rot))
            throw new InvalidOperationException(
                "W-course placement needs Goal-N objects (goal world position, keep y, face the next goal, +4 forward).");
        mjDriver.transform.SetPositionAndRotation(pos, rot);
        if (mjDriver.baseLink != null)
            mjDriver.baseLink.transform.SetPositionAndRotation(pos, rot * Quaternion.Euler(0f, -90f, 0f));
        var line = "placed car at " + pos + " yaw " + rot.eulerAngles.y
            + " (Goal-1 world position, y kept, facing Goal-2, +4 forward)";
        Debug.Log("[JetRacerWCourseMuJoCoSetup] " + line);
        return line;
    }

    /// <summary>
    /// Static MuJoCo plane under the wheels, same idea as Real2SimCourse's
    /// MuJoCoFloor. The kit road is Unity meshes, which these wheel geoms
    /// do not collide with. The plane sits 2 mm (scaled) under the wheel
    /// contact so the free joint rests instead of falling through.
    /// </summary>
    public static string EnsureMuJoCoFloor()
    {
        var old = GameObject.Find("MuJoCoFloor");
        if (old != null) UnityEngine.Object.DestroyImmediate(old);

        float contactY = WheelContactY(out float unitsPerMetre);
        Bounds track = TrackBounds();
        var floor = new GameObject("MuJoCoFloor");
        floor.layer = 2;
        floor.transform.position = new Vector3(track.center.x, contactY, track.center.z);
        floor.transform.rotation = Quaternion.identity;
        var geom = floor.AddComponent<MjGeom>();
        geom.ShapeType = MjShapeComponent.ShapeTypes.Plane;
        geom.Plane.Extents = new Vector2(
            Mathf.Max(track.extents.x, 1f),
            Mathf.Max(track.extents.z, 1f));
        geom.Mass = 0f;
        geom.Density = 0f;
        var line = "MuJoCoFloor y=" + contactY.ToString("0.###")
            + " clearance_m=0.002 scale=" + unitsPerMetre
            + " extents=" + geom.Plane.Extents
            + " (plane 2 mm under wheel contact)";
        Debug.Log("[JetRacerWCourseMuJoCoSetup] " + line);
        return line;
    }

    static float WheelContactY(out float unitsPerMetre)
    {
        float bottom = float.PositiveInfinity;
        unitsPerMetre = 1f;
        foreach (var geom in UnityEngine.Object.FindObjectsByType<MjGeom>(FindObjectsSortMode.None))
        {
            if (!geom.name.Contains("wheel_collision")) continue;
            float scale = geom.transform.lossyScale.x;
            float radius = geom.Cylinder.Radius * scale;
            unitsPerMetre = scale;
            bottom = Mathf.Min(bottom, geom.transform.position.y - radius);
        }
        if (float.IsPositiveInfinity(bottom))
            throw new InvalidOperationException("MuJoCoFloor needs wheel_collision geoms.");
        return bottom - 0.002f * unitsPerMetre;
    }

    static Bounds TrackBounds()
    {
        var model = GameObject.Find("JetRacerMuJoCoModel");
        var car = GameObject.Find("JetRacerMuJoCoCar");
        bool any = false;
        Bounds bounds = new Bounds(Vector3.zero, Vector3.one);
        foreach (var rend in UnityEngine.Object.FindObjectsByType<Renderer>(FindObjectsSortMode.None))
        {
            if (rend == null) continue;
            if (model != null && rend.transform.IsChildOf(model.transform)) continue;
            if (car != null && rend.transform.IsChildOf(car.transform)) continue;
            if (!any)
            {
                bounds = rend.bounds;
                any = true;
            }
            else
            {
                bounds.Encapsulate(rend.bounds);
            }
        }
        return bounds;
    }

    /// <summary>
    /// The W-course Sentis clone imported a MuJoCo body at the origin and left
    /// the driver unwired, so the track shows no car. Rebuild that rig like the
    /// real2sim scene and put it on the course.
    /// </summary>
    public static void PlaceSentisCar()
    {
        const string scenePath = "Assets/Scenes/w-course-jetracer-sentis.unity";
        var scene = EditorSceneManager.OpenScene(scenePath, OpenSceneMode.Single);
        var driver = UnityEngine.Object.FindFirstObjectByType<MuJoCoCarDriver>();
        if (driver == null)
            driver = EnsureCarInOpenScene(17.6f);
        else
        {
            FinishLikeHomeTrack(driver, 17.6f);
            PlaceOnTrack(driver);
        }
        EnsureMuJoCoFloor();
        EditorSceneManager.MarkSceneDirty(scene);
        EditorSceneManager.SaveScene(scene);
        Debug.Log("[JetRacerWCourseMuJoCoSetup] saved " + scenePath
            + " baseLink=" + (driver.baseLink != null));
        EditorApplication.Exit(driver.baseLink != null ? 0 : 1);
    }

    private static void DestroyExisting(string name)
    {
        var go = GameObject.Find(name);
        if (go != null) UnityEngine.Object.DestroyImmediate(go);
    }
}
