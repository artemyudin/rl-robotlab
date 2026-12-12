using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text.RegularExpressions;
using Mujoco;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

/// <summary>
/// Replaces the kit W-course with the mjlab training gym: SI meshes from
/// gym_road/curb/grass, curb boxes from centerline.json, Goal-1..N from
/// goals.json, and a MuJoCo plane at road_z.
/// </summary>
public static class WCourseGymSetup
{
    const float CorridorM = 0.80f;
    const float WallHeight = 0.30f;
    const float WallThickness = 0.025f;
    const float GoalHeight = 0.02f;
    const float GoalThickness = 0.025f;

    public static void BuildSentisTrack()
    {
        const string scenePath = "Assets/Scenes/w-course-jetracer-sentis.unity";
        var scene = EditorSceneManager.OpenScene(scenePath, OpenSceneMode.Single);
        var driver = UnityEngine.Object.FindFirstObjectByType<MuJoCoCarDriver>();
        if (driver == null)
            driver = JetRacerWCourseMuJoCoSetup.EnsureCarInOpenScene(1f, placeOnKit: false);
        foreach (var line in Install(driver))
            Debug.Log("[WCourseGymSetup] " + line);
        EditorSceneManager.MarkSceneDirty(scene);
        EditorSceneManager.SaveScene(scene);
        Debug.Log("[WCourseGymSetup] saved " + scenePath);
        EditorApplication.Exit(0);
    }

    public static string[] Install(MuJoCoCarDriver driver)
    {
        if (driver == null)
            throw new InvalidOperationException("W-course gym needs a MuJoCo car.");

        var assets = Path.GetFullPath(Path.Combine(
            Application.dataPath, "..", "..", "rl_agent", "jetracer", "tasks", "assets", "wcourse"));
        var centerlinePath = Path.Combine(assets, "centerline.json");
        var goalsPath = Path.Combine(assets, "goals.json");
        if (!File.Exists(centerlinePath) || !File.Exists(goalsPath))
            throw new FileNotFoundException("W-course gym json missing under " + assets);

        var centerlineJson = File.ReadAllText(centerlinePath);
        var goalsJson = File.ReadAllText(goalsPath);
        var centerline = ParseVec2Array(centerlineJson, "centerline_local_m");
        if (centerline.Count < 3)
            throw new InvalidOperationException("centerline.json has no centerline_local_m.");
        var spawn = ParseVec3(centerlineJson, "spawn_local_m");
        float yaw = ParseFloat(centerlineJson, "spawn_yaw_rad");

        HideKit();
        var old = GameObject.Find("WCourseGym");
        if (old != null) UnityEngine.Object.DestroyImmediate(old);
        var oldFloor = GameObject.Find("MuJoCoFloor");
        if (oldFloor != null) UnityEngine.Object.DestroyImmediate(oldFloor);

        var rootGo = new GameObject("WCourseGym");
        var gym = rootGo.AddComponent<WCourseGym>();

        var roadMat = MakeMaterial("asphalt", Path.Combine(assets, "textures", "asphalt.png"), new Color(0.18f, 0.18f, 0.20f));
        var curbMat = MakeMaterial("curb", Path.Combine(assets, "textures", "curb.png"), new Color(0.85f, 0.85f, 0.82f));
        var grassMat = MakeMaterial("grass", Path.Combine(assets, "textures", "grass.png"), new Color(0.28f, 0.52f, 0.24f));
        AddVisual(rootGo.transform, "Road", Path.Combine(assets, "gym_road.obj"), roadMat);
        AddVisual(rootGo.transform, "CurbVisualL", Path.Combine(assets, "gym_curb_l.obj"), curbMat);
        AddVisual(rootGo.transform, "CurbVisualR", Path.Combine(assets, "gym_curb_r.obj"), curbMat);
        AddVisual(rootGo.transform, "Grass", Path.Combine(assets, "gym_grass.obj"), grassMat);

        float wallOffset = 0.5f * CorridorM + 0.5f * WallThickness;
        int curbs = 0;
        curbs += AddCurbLoop(rootGo.transform, Offset(centerline, wallOffset));
        curbs += AddCurbLoop(rootGo.transform, Offset(centerline, -wallOffset));
        int goals = AddGoals(rootGo.transform, goalsJson);
        AddFloor(rootGo.transform);

        driver.transform.localScale = Vector3.one;
        var model = GameObject.Find("JetRacerMuJoCoModel");
        if (model != null) model.transform.localScale = Vector3.one;
        driver.wheelFenceContactCountsAsCrash = true;

        var heading = new Vector3(Mathf.Cos(yaw), 0f, Mathf.Sin(yaw));
        var rot = Quaternion.LookRotation(heading, Vector3.up);
        var pos = new Vector3(spawn.x, WCourseGym.RoadZ + WCourseGym.BaseHeight, spawn.y);
        driver.transform.SetPositionAndRotation(pos, rot);
        if (driver.baseLink != null)
            driver.baseLink.transform.SetPositionAndRotation(pos, rot * Quaternion.Euler(0f, -90f, 0f));
        gym.spawnPosition = pos;
        gym.spawnRotation = rot;

        var cc = driver.GetComponent<CarController>();
        if (cc != null)
        {
            cc.SetUpGoalsArray();
            if (cc.goals != null && cc.goals.Count > 0)
                cc.goalIndex = cc.goals.Count - 1;
        }
        Debug.Log("[WCourseGymSetup] curbs=" + curbs + " goals=" + goals + " spawn=" + pos);
        var viewer = ConfirmViewer(driver);
        return new[]
        {
            "placed car at " + pos + " yaw " + rot.eulerAngles.y
                + " (centerline spawn, road_z+0.03375, scale 1)",
            "MuJoCoFloor y=" + WCourseGym.RoadZ.ToString("0.###", CultureInfo.InvariantCulture)
                + " clearance_m=0.002 scale=1 (training road plane)",
            "goals: Goal-1 green, one at a time, advances on MuJoCo contact",
            viewer[0],
            viewer[1],
        };
    }

    /// <summary>
    /// The directional light has to be the sun, and the road normals have to
    /// face up, or the track renders black. Debug spheres are the kit
    /// perception markers: one new object per lidar hit per physics step.
    /// </summary>
    public static string[] ConfirmViewer(MuJoCoCarDriver driver)
    {
        var lightGo = GameObject.Find("Directional Light");
        var light = lightGo != null ? lightGo.GetComponent<Light>() : null;
        if (light == null || !light.enabled || light.type != LightType.Directional)
            throw new InvalidOperationException("Sentis scene needs an enabled Directional Light.");
        RenderSettings.sun = light;

        var road = GameObject.Find("Road");
        if (road != null)
        {
            var mesh = road.GetComponent<MeshFilter>() != null
                ? road.GetComponent<MeshFilter>().sharedMesh
                : null;
            if (mesh != null && mesh.normals != null && mesh.normals.Length > 0)
            {
                float sum = 0f;
                int n = 0;
                var normals = mesh.normals;
                for (int i = 0; i < normals.Length; i += 64)
                {
                    sum += normals[i].y;
                    n++;
                }
                float mean = sum / Mathf.Max(n, 1);
                if (mean < 0.2f)
                    throw new InvalidOperationException(
                        "Road normals point down (mean y=" + mean.ToString("0.###")
                        + "); the directional light will not light the track.");
            }
        }

        if (driver != null)
        {
            var cc = driver.GetComponent<CarController>();
            if (cc != null) cc.spherePrefab = null;
        }

        return new[]
        {
            "lighting: Directional Light intensity "
                + light.intensity.ToString("0.##", CultureInfo.InvariantCulture)
                + ", sun assigned, road normals +Y",
            "debug spheres off",
        };
    }

    static void HideKit()
    {
        foreach (var name in new[] { "Track", "Goals", "Obstacles", "PerceptionObjects" })
        {
            var go = GameObject.Find(name);
            if (go != null) go.SetActive(false);
        }
    }

    static void AddFloor(Transform parent)
    {
        var floor = new GameObject("MuJoCoFloor");
        floor.layer = 2;
        floor.transform.SetParent(parent, false);
        floor.transform.localPosition = new Vector3(0f, WCourseGym.RoadZ, 0f);
        floor.transform.localRotation = Quaternion.identity;
        var geom = floor.AddComponent<MjGeom>();
        geom.ShapeType = MjShapeComponent.ShapeTypes.Plane;
        geom.Plane.Extents = new Vector2(20f, 20f);
        geom.Mass = 0f;
        geom.Density = 0f;
    }

    static void AddVisual(Transform parent, string name, string objPath, Material material)
    {
        if (!File.Exists(objPath))
            throw new FileNotFoundException("Missing gym mesh.", objPath);
        var mesh = LoadObj(objPath);
        mesh.name = name;
        var dir = "Assets/WCourseGym/Meshes";
        Directory.CreateDirectory(Path.Combine(Application.dataPath, "WCourseGym", "Meshes"));
        var assetPath = dir + "/" + name + ".asset";
        var existing = AssetDatabase.LoadAssetAtPath<Mesh>(assetPath);
        if (existing != null) AssetDatabase.DeleteAsset(assetPath);
        AssetDatabase.CreateAsset(mesh, assetPath);
        mesh = AssetDatabase.LoadAssetAtPath<Mesh>(assetPath);

        var go = new GameObject(name);
        go.transform.SetParent(parent, false);
        go.AddComponent<MeshFilter>().sharedMesh = mesh;
        var rend = go.AddComponent<MeshRenderer>();
        rend.sharedMaterial = material;
    }

    static int AddCurbLoop(Transform parent, List<Vector2> loop)
    {
        int n = loop.Count;
        float mean = 0f;
        for (int i = 0; i < n; i++)
            mean += Vector2.Distance(loop[i], loop[(i + 1) % n]);
        mean /= n;
        int step = Mathf.Max(1, Mathf.RoundToInt(0.06f / Mathf.Max(mean, 1e-3f)));
        var idxs = new List<int>();
        for (int i = 0; i < n; i += step) idxs.Add(i);
        if (idxs[idxs.Count - 1] % n != 0) idxs.Add(n);

        int count = 0;
        for (int k = 0; k < idxs.Count - 1; k++)
        {
            int i = idxs[k];
            int j = idxs[k + 1] >= n ? 0 : idxs[k + 1];
            if (j == i) continue;
            var p0 = loop[i % n];
            var p1 = loop[j % n];
            var seg = p1 - p0;
            float length = seg.magnitude;
            if (length < 1e-4f) continue;
            var mid = 0.5f * (p0 + p1);
            var dir = new Vector3(seg.x, 0f, seg.y).normalized;
            var box = GameObject.CreatePrimitive(PrimitiveType.Cube);
            box.name = "Curb";
            box.transform.SetParent(parent, false);
            box.transform.position = new Vector3(mid.x, WCourseGym.RoadZ + 0.5f * WallHeight, mid.y);
            box.transform.rotation = Quaternion.LookRotation(dir, Vector3.up);
            box.transform.localScale = new Vector3(WallThickness, WallHeight, length + WallThickness);
            var rend = box.GetComponent<Renderer>();
            if (rend != null) rend.enabled = false;
            var mj = box.AddComponent<MjGeom>();
            mj.ShapeType = MjShapeComponent.ShapeTypes.Box;
            mj.Box.Extents = Vector3.one * 0.5f;
            mj.Mass = 0f;
            mj.Density = 0f;
            count++;
        }
        return count;
    }

    static int AddGoals(Transform parent, string json)
    {
        var matches = Regex.Matches(
            json,
            "\"index\"\\s*:\\s*(\\d+)[\\s\\S]*?\"pos_local_m\"\\s*:\\s*\\[\\s*([-0-9.eE]+)\\s*,\\s*([-0-9.eE]+)[\\s\\S]*?\"half_width_m\"\\s*:\\s*([-0-9.eE]+)");
        var goals = new List<(int index, float x, float y, float halfW)>();
        foreach (Match m in matches)
        {
            goals.Add((
                int.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture),
                float.Parse(m.Groups[2].Value, CultureInfo.InvariantCulture),
                float.Parse(m.Groups[3].Value, CultureInfo.InvariantCulture),
                float.Parse(m.Groups[4].Value, CultureInfo.InvariantCulture)));
        }
        goals.Sort((a, b) => a.index.CompareTo(b.index));
        for (int i = 0; i < goals.Count; i++)
        {
            var g = goals[i];
            var nxt = goals[(i + 1) % goals.Count];
            float dx = nxt.x - g.x;
            float dy = nxt.y - g.y;
            var travel = new Vector3(dx, 0f, dy);
            if (travel.sqrMagnitude < 1e-8f) travel = Vector3.forward;
            var box = GameObject.CreatePrimitive(PrimitiveType.Cube);
            box.name = "Goal-" + g.index;
            box.layer = 0;
            box.transform.SetParent(parent, false);
            box.transform.position = new Vector3(g.x, 0.5f * GoalHeight + 0.032f, g.y);
            box.transform.rotation = Quaternion.LookRotation(travel.normalized, Vector3.up);
            float width = Mathf.Min(g.halfW, 0.5f * CorridorM) * 2f;
            box.transform.localScale = new Vector3(width, GoalHeight, GoalThickness * 2f);
            WCourseGym.AddGoalSensor(box);
            var rend = box.GetComponent<Renderer>();
            if (rend != null)
            {
                var mat = new Material(Shader.Find("Standard"));
                // Goal-1 is the gate ahead of the centerline spawn. The rest stay grey.
                mat.color = i == 0 ? Color.green : Color.grey;
                rend.sharedMaterial = mat;
            }
        }
        return goals.Count;
    }

    static List<Vector2> Offset(List<Vector2> line, float offset)
    {
        int n = line.Count;
        var result = new List<Vector2>(n);
        for (int i = 0; i < n; i++)
        {
            var prev = line[(i + n - 1) % n];
            var next = line[(i + 1) % n];
            var tang = next - prev;
            if (tang.sqrMagnitude < 1e-12f) tang = Vector2.right;
            tang.Normalize();
            var normal = new Vector2(-tang.y, tang.x);
            result.Add(line[i] + offset * normal);
        }
        return result;
    }

    static Material MakeMaterial(string name, string pngPath, Color fallback)
    {
        Directory.CreateDirectory(Path.Combine(Application.dataPath, "WCourseGym"));
        var texPath = "Assets/WCourseGym/" + name + ".png";
        var absTex = Path.Combine(Application.dataPath, "WCourseGym", name + ".png");
        if (File.Exists(pngPath) && !File.Exists(absTex))
            File.Copy(pngPath, absTex);
        AssetDatabase.ImportAsset(texPath);
        var tex = AssetDatabase.LoadAssetAtPath<Texture2D>(texPath);
        var matPath = "Assets/WCourseGym/" + name + ".mat";
        var mat = AssetDatabase.LoadAssetAtPath<Material>(matPath);
        if (mat == null)
        {
            mat = new Material(Shader.Find("Standard"));
            AssetDatabase.CreateAsset(mat, matPath);
        }
        if (tex != null) mat.mainTexture = tex;
        mat.color = tex != null ? Color.white : fallback;
        EditorUtility.SetDirty(mat);
        return mat;
    }

    static Mesh LoadObj(string path)
    {
        var positions = new List<Vector3>();
        foreach (var raw in File.ReadLines(path))
        {
            var line = raw.Trim();
            if (!line.StartsWith("v ")) continue;
            var p = line.Split((char[])null, StringSplitOptions.RemoveEmptyEntries);
            float x = float.Parse(p[1], CultureInfo.InvariantCulture);
            float y = float.Parse(p[2], CultureInfo.InvariantCulture);
            float z = float.Parse(p[3], CultureInfo.InvariantCulture);
            // MuJoCo Z-up (x, y, z) → Unity Y-up (x, z, y).
            positions.Add(new Vector3(x, z, y));
        }
        return FinishMesh(path, positions);
    }

    static Mesh FinishMesh(string path, List<Vector3> positions)
    {
        var texcoords = new List<Vector2>();
        var verts = new List<Vector3>();
        var uvs = new List<Vector2>();
        var tris = new List<int>();
        foreach (var raw in File.ReadLines(path))
        {
            var line = raw.Trim();
            if (line.StartsWith("vt "))
            {
                var p = line.Split((char[])null, StringSplitOptions.RemoveEmptyEntries);
                texcoords.Add(new Vector2(
                    float.Parse(p[1], CultureInfo.InvariantCulture),
                    float.Parse(p[2], CultureInfo.InvariantCulture)));
            }
            else if (line.StartsWith("f "))
            {
                var p = line.Split((char[])null, StringSplitOptions.RemoveEmptyEntries);
                int baseIndex = verts.Count;
                for (int c = 1; c < p.Length; c++)
                {
                    var bits = p[c].Split('/');
                    int vi = int.Parse(bits[0], CultureInfo.InvariantCulture) - 1;
                    verts.Add(positions[vi]);
                    if (bits.Length > 1 && bits[1].Length > 0 && texcoords.Count > 0)
                    {
                        int ti = int.Parse(bits[1], CultureInfo.InvariantCulture) - 1;
                        if (ti >= 0 && ti < texcoords.Count) uvs.Add(texcoords[ti]);
                        else uvs.Add(Vector2.zero);
                    }
                    else uvs.Add(Vector2.zero);
                }
                // OBJ winding points down after the Z-up to Y-up swap, so the
                // lit side of the road faces the ground. Reverse it.
                for (int c = 2; c < p.Length - 1; c++)
                {
                    tris.Add(baseIndex);
                    tris.Add(baseIndex + c);
                    tris.Add(baseIndex + c - 1);
                }
            }
        }
        var mesh = new Mesh();
        mesh.indexFormat = verts.Count > 65535
            ? UnityEngine.Rendering.IndexFormat.UInt32
            : UnityEngine.Rendering.IndexFormat.UInt16;
        mesh.SetVertices(verts);
        mesh.SetUVs(0, uvs);
        mesh.SetTriangles(tris, 0);
        mesh.RecalculateNormals();
        mesh.RecalculateBounds();
        return mesh;
    }

    static List<Vector2> ParseVec2Array(string json, string key)
    {
        int i = json.IndexOf("\"" + key + "\"", StringComparison.Ordinal);
        if (i < 0) return new List<Vector2>();
        int lb = json.IndexOf('[', i);
        int depth = 0;
        int end = lb;
        for (int k = lb; k < json.Length; k++)
        {
            if (json[k] == '[') depth++;
            else if (json[k] == ']')
            {
                depth--;
                if (depth == 0) { end = k; break; }
            }
        }
        var slice = json.Substring(lb, end - lb + 1);
        var list = new List<Vector2>();
        foreach (Match m in Regex.Matches(slice, @"\[\s*([-0-9.eE]+)\s*,\s*([-0-9.eE]+)\s*\]"))
        {
            list.Add(new Vector2(
                float.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture),
                float.Parse(m.Groups[2].Value, CultureInfo.InvariantCulture)));
        }
        return list;
    }

    static Vector3 ParseVec3(string json, string key)
    {
        var m = Regex.Match(json, "\"" + key + "\"\\s*:\\s*\\[\\s*([-0-9.eE]+)\\s*,\\s*([-0-9.eE]+)\\s*,\\s*([-0-9.eE]+)");
        if (!m.Success) throw new InvalidOperationException("missing " + key);
        return new Vector3(
            float.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture),
            float.Parse(m.Groups[2].Value, CultureInfo.InvariantCulture),
            float.Parse(m.Groups[3].Value, CultureInfo.InvariantCulture));
    }

    static float ParseFloat(string json, string key)
    {
        var m = Regex.Match(json, "\"" + key + "\"\\s*:\\s*([-0-9.eE]+)");
        if (!m.Success) throw new InvalidOperationException("missing " + key);
        return float.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture);
    }
}
