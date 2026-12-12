using Mujoco;
using UnityEngine;

/// <summary>
/// Training W-course (<c>Mjlab-WCourse-Flat-JetRacer</c>) inside the Sentis scene.
/// The editor builds the meshes, curb boxes and floor; play uses the saved spawn.
/// Spawn matches <c>WCourseTerrainCfg.spawn_origin_local</c> plus the robot's
/// 0.03375 m base height, so the wheels sit 2 mm above <c>road_z</c>.
/// </summary>
public class WCourseGym : MonoBehaviour
{
    public const float RoadZ = 0.03f;
    public const float BaseHeight = 0.03375f;

    public Vector3 spawnPosition;
    public Quaternion spawnRotation = Quaternion.identity;

    void Awake()
    {
        for (int i = 1; ; i++)
        {
            var goal = GameObject.Find("Goal-" + i);
            if (goal == null) break;
            var geom = goal.GetComponentInChildren<MjGeom>(true);
            if (geom == null) AddGoalSensor(goal);
            else MakeGoalSensorPassive(geom);
        }
    }

    /// <summary>
    /// MuJoCo box used only to measure overlap. contype 0 so it is not a
    /// contact and cannot stop the car. This MuJoCo build treats a solver
    /// time of 0 as a normal solid contact.
    /// </summary>
    public static void AddGoalSensor(GameObject goal)
    {
        if (goal == null || goal.GetComponentInChildren<MjGeom>(true) != null) return;
        var col = goal.GetComponent<Collider>();
        if (col != null)
        {
            if (Application.isPlaying) Destroy(col);
            else DestroyImmediate(col);
        }
        var sensor = new GameObject("GoalSensor");
        sensor.transform.SetParent(goal.transform, false);
        // Parent visual is 0.02 tall. This lifts a 0.16 m box so its bottom
        // sits just above the road plane and the wheels can overlap it.
        sensor.transform.localPosition = new Vector3(0f, 4.15f, 0f);
        sensor.transform.localScale = new Vector3(1f, 8f, 6f);
        var mj = sensor.AddComponent<MjGeom>();
        mj.ShapeType = MjShapeComponent.ShapeTypes.Box;
        mj.Box.Extents = Vector3.one * 0.5f;
        mj.Mass = 0f;
        mj.Density = 0f;
        MakeGoalSensorPassive(mj);
    }

    public static void MakeGoalSensorPassive(MjGeom mj)
    {
        if (mj == null) return;
        var settings = mj.Settings;
        var filtering = settings.Filtering;
        filtering.Contype = 0;
        filtering.Conaffinity = 0;
        filtering.Group = 1;
        settings.Filtering = filtering;
        var solver = settings.Solver;
        var solRef = solver.SolRef;
        solRef.TimeConst = 0.02f;
        solRef.DampRatio = 1f;
        solver.SolRef = solRef;
        settings.Solver = solver;
        mj.Settings = settings;
    }

    public void ApplySpawn(MuJoCoCarDriver car)
    {
        if (car == null) return;
        car.wheelFenceContactCountsAsCrash = true;
        car.ResetPose(spawnPosition, spawnRotation);
        var cc = car.GetComponent<CarController>();
        if (cc == null) return;
        cc.SetUpGoalsArray();
        // goalIndex is the last gate passed. count-1 makes Goal-1 the one ahead.
        if (cc.goals != null && cc.goals.Count > 0)
            cc.goalIndex = cc.goals.Count - 1;
        cc.UpdateGoalStates();
    }
}
