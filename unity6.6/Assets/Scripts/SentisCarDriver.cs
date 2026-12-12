using System;
using UnityEngine;
using UnityEngine.SceneManagement;

/// <summary>
/// Plays an mjlab JetRacer policy inside the gym. Observation and action
/// follow docs/jetracer-onnx-contract.md: speed, sideslip, 29 rays in
/// monotonic order, then SetControls(-steer, throttle).
/// Runs after <see cref="CarController"/> and holds applyForceDone so the
/// ROS command path cannot overwrite the policy.
/// </summary>
[DefaultExecutionOrder(100)]
public sealed class SentisCarDriver : MonoBehaviour
{
    // LIDAR_ANGLES_DEG. + is right. Not the Unity directions enum.
    static readonly float[] Angles =
    {
        -90f, -60f, -30f,
        -27.5f, -25f, -22.5f, -20f, -17.5f, -15f, -12.5f, -10f, -7.5f, -5f, -2.5f,
        0f,
        2.5f, 5f, 7.5f, 10f, 12.5f, 15f, 17.5f, 20f, 22.5f, 25f, 27.5f,
        30f, 60f, 90f,
    };

    const float MaxRangeM = 10f;
    const float SideslipDeadzone = 0.05f;

    [Tooltip("Home, oval, chicane: -10. W-course policies: 6 (they were not trained to stop).")]
    public float minReverseWheelVel = -10f;

    [Tooltip("Which export this scene was built with. Not read at runtime.")]
    public string policyNote = "";

    MuJoCoCarDriver _car;
    CarController[] _legacy;
    Transform _laser;
    LayerMask _mask;
    OnnxPolicy _policy;
    readonly float[] _obs = new float[OnnxPolicy.ObsDim];

    void Awake()
    {
        _car = GetComponent<MuJoCoCarDriver>();
        if (_car == null) _car = FindFirstObjectByType<MuJoCoCarDriver>();
        _legacy = FindObjectsByType<CarController>(FindObjectsInactive.Include, FindObjectsSortMode.None);
        _laser = FindLaser();
        _mask = _legacy != null && _legacy.Length > 0 && _legacy[0].layerMask.value != 0
            ? _legacy[0].layerMask
            : Physics.DefaultRaycastLayers;
        HoldLegacy();
        if (_car != null) _car.minReverseWheelVel = minReverseWheelVel;
    }

    void Start()
    {
        AttachViewerCameras();
        PlaceOnWCourse();
        _policy = OnnxPolicy.Open();
        Debug.Log($"[SentisCarDriver] {policyNote} policy {_policy.Path} input {_policy.InputName} -> {_policy.OutputName}");
    }

    void PlaceOnWCourse()
    {
        var scene = SceneManager.GetActiveScene().name;
        if (scene.IndexOf("w-course", StringComparison.OrdinalIgnoreCase) < 0) return;
        if (_car == null) return;
        var gym = FindFirstObjectByType<WCourseGym>();
        if (gym != null)
        {
            gym.ApplySpawn(_car);
            Debug.Log("[SentisCarDriver] W-course gym spawn " + gym.spawnPosition);
            return;
        }
        if (!MuJoCoCarDriver.TryPhysXCourseSpawn(0, out var pos, out var rot)) return;
        _car.ResetPose(pos, rot);
        Debug.Log("[SentisCarDriver] W-course spawn " + pos);
    }

    /// <summary>
    /// SimController used to add these at play. The Sentis scene has no RosNode,
    /// so the overhead view would stay locked to the authored camera.
    /// Wheel zooms, right-drag orbits, middle-click returns to the fitted view.
    /// P switches between that view and the on-car camera.
    /// </summary>
    void AttachViewerCameras()
    {
        if (FindFirstObjectByType<CameraViewSwitcher>() == null)
            gameObject.AddComponent<CameraViewSwitcher>();
        var hud = FindFirstObjectByType<HudOverlay>();
        if (hud == null) hud = gameObject.AddComponent<HudOverlay>();
        hud.speedOnly = true;

        var camGo = GameObject.Find("Main Camera");
        if (camGo == null || camGo.GetComponent<Camera>() == null)
        {
            Debug.LogWarning("[SentisCarDriver] no 'Main Camera' to frame the course with");
            return;
        }
        if (camGo.GetComponent<OverheadCameraFit>() == null)
        {
            var fit = camGo.AddComponent<OverheadCameraFit>();
            var course = FindFirstObjectByType<Real2SimCourse>();
            if (course != null && course.scale < 5f)
                fit.minHeight = 2f;
        }
    }

    void FixedUpdate()
    {
        if (_policy == null || _car == null) return;
        HoldLegacy();
        if (_car.HasCrashed)
        {
            var gym = FindFirstObjectByType<WCourseGym>();
            if (gym != null)
            {
                gym.ApplySpawn(_car);
                return;
            }
        }
        FillObservation();
        var actions = _policy.Evaluate(_obs);
        // Contract: actions[0] throttle, actions[1] steer with + = left.
        // SetControls uses Unity +steer = right.
        _car.SetControls(-actions[1], actions[0]);
    }

    void OnDestroy()
    {
        _policy?.Dispose();
        _policy = null;
    }

    void HoldLegacy()
    {
        if (_legacy == null) return;
        for (int i = 0; i < _legacy.Length; i++)
        {
            if (_legacy[i] != null) _legacy[i].applyForceDone = true;
        }
    }

    void FillObservation()
    {
        var world = _car.GetWorldVelocity();
        var local = _car.transform.InverseTransformDirection(world);
        float vx = local.z;
        float vy = -local.x;
        _obs[0] = vx;
        float planar = Mathf.Sqrt(vx * vx + vy * vy);
        _obs[1] = planar <= SideslipDeadzone
            ? 0f
            : Mathf.Atan2(vy, Mathf.Max(vx, 1e-3f)) / Mathf.PI;

        var origin = _laser != null ? _laser.position : _car.transform.position;
        var forward = _car.transform.forward;
        var up = _car.transform.up;
        var root = _car.transform;
        for (int i = 0; i < Angles.Length; i++)
        {
            var dir = Quaternion.AngleAxis(Angles[i], up) * forward;
            _obs[2 + i] = RayRange(origin, dir, root);
        }
    }

    float RayRange(Vector3 origin, Vector3 dir, Transform carRoot)
    {
        var hits = Physics.RaycastAll(origin, dir, MaxRangeM, _mask, QueryTriggerInteraction.Ignore);
        float best = float.MaxValue;
        for (int i = 0; i < hits.Length; i++)
        {
            var col = hits[i].collider;
            if (col == null) continue;
            if (col.transform == carRoot || col.transform.IsChildOf(carRoot)) continue;
            if (hits[i].distance < best) best = hits[i].distance;
        }
        if (best == float.MaxValue || best < 0f) return 1f;
        return Mathf.Clamp01(best / MaxRangeM);
    }

    Transform FindLaser()
    {
        var all = FindObjectsByType<Transform>(FindObjectsInactive.Include, FindObjectsSortMode.None);
        for (int i = 0; i < all.Length; i++)
        {
            if (all[i] != null && all[i].name == "laser_link") return all[i];
        }
        return null;
    }
}
