using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

/// <summary>
/// Exports the hand-built <c>w-course-jetracer</c> Race Track Construction Kit
/// tiles into mjlab assets: SI-scaled OBJ meshes + a tile layout JSON.
///
/// Menu: Tools → JetRacer MuJoCo → Export W-Course For Mjlab
/// CLI:  Unity -batchmode -quit -projectPath unity6.6
///         -executeMethod ExportWCourseForMjlab.Export
/// </summary>
public static class ExportWCourseForMjlab
{
    private const string SourceScenePath = "Assets/Scenes/w-course-jetracer.unity";
    private const float SimUnitsPerMeter = 17.6f;

    // Repo-relative: unity6.6/Assets/Editor → ../../rl_agent/...
    private static string OutDir
    {
        get
        {
            string assets = Application.dataPath; // .../unity6.6/Assets
            string repo = Path.GetFullPath(Path.Combine(assets, "..", ".."));
            return Path.Combine(repo, "rl_agent", "jetracer", "tasks", "assets", "wcourse");
        }
    }

    [MenuItem("Tools/JetRacer MuJoCo/Export W-Course For Mjlab")]
    public static void Export()
    {
        var scene = EditorSceneManager.OpenScene(SourceScenePath, OpenSceneMode.Single);
        var track = GameObject.Find("Track");
        if (track == null)
            throw new InvalidOperationException("Scene has no root GameObject named Track");

        Directory.CreateDirectory(OutDir);

        var tiles = new List<TileRec>();
        var meshFilters = track.GetComponentsInChildren<MeshFilter>(true);
        var combined = new List<CombineInstance>();
        var kindVerts = new Dictionary<string, List<CombineInstance>>();

        foreach (var mf in meshFilters)
        {
            if (mf == null || mf.sharedMesh == null) continue;
            string kind = PrefabKind(mf.gameObject);
            if (kind == null) continue; // skip grass / goals / misc

            Transform t = mf.transform;
            // Prefer the prefab root transform for layout (kind + pose).
            Transform root = PrefabUtility.GetNearestPrefabInstanceRoot(mf.gameObject)?.transform ?? t;
            if (!tiles.Exists(r => r.root == root))
            {
                tiles.Add(new TileRec
                {
                    root = root,
                    kind = kind,
                    pos = root.position / SimUnitsPerMeter,
                    rot = root.rotation,
                    scale = root.lossyScale,
                });
            }

            var ci = new CombineInstance
            {
                mesh = mf.sharedMesh,
                transform = ScaleMatrix(1f / SimUnitsPerMeter) * t.localToWorldMatrix,
            };
            combined.Add(ci);
            if (!kindVerts.ContainsKey(kind)) kindVerts[kind] = new List<CombineInstance>();
            kindVerts[kind].Add(ci);
        }

        // Per-kind OBJs (MuJoCo mesh assets) + one combined visual.
        foreach (var kv in kindVerts)
            WriteObj(Path.Combine(OutDir, kv.Key + ".obj"), kv.Value);

        WriteObj(Path.Combine(OutDir, "track_combined.obj"), combined);

        // Layout JSON (SI meters, MuJoCo XY = Unity XZ).
        var sb = new StringBuilder();
        sb.AppendLine("{");
        sb.AppendLine("  \"source_scene\": \"unity6.6/Assets/Scenes/w-course-jetracer.unity\",");
        sb.AppendLine("  \"sim_units_per_meter\": " + SimUnitsPerMeter.ToString(CultureInfo.InvariantCulture) + ",");
        sb.AppendLine("  \"axis\": \"mujoco_xy_from_unity_xz\",");
        sb.AppendLine("  \"tiles\": [");
        for (int i = 0; i < tiles.Count; i++)
        {
            var r = tiles[i];
            Vector3 p = r.pos;
            Quaternion q = r.rot;
            // Unity quat (x,y,z,w) with Y-up → MuJoCo (x,z as y) yaw about Z.
            float yaw = r.root.eulerAngles.y * Mathf.Deg2Rad;
            sb.Append("    {\"kind\": \"" + r.kind + "\",");
            sb.Append(" \"pos\": [" + F(p.x) + ", " + F(p.z) + ", " + F(p.y) + "],");
            sb.Append(" \"yaw\": " + F(yaw) + ",");
            sb.Append(" \"unity_pos\": [" + F(r.root.position.x) + ", " + F(r.root.position.y) + ", " + F(r.root.position.z) + "],");
            sb.Append(" \"unity_euler_y\": " + F(r.root.eulerAngles.y));
            sb.Append("}");
            sb.AppendLine(i + 1 < tiles.Count ? "," : "");
        }
        sb.AppendLine("  ]");
        sb.AppendLine("}");
        File.WriteAllText(Path.Combine(OutDir, "tiles_si.json"), sb.ToString());

        // Bounds for terrain size.
        var b = new Bounds(tiles[0].pos, Vector3.zero);
        foreach (var r in tiles) b.Encapsulate(r.pos);
        File.WriteAllText(
            Path.Combine(OutDir, "bounds_si.json"),
            "{\n  \"min\": [" + F(b.min.x) + ", " + F(b.min.z) + "],\n" +
            "  \"max\": [" + F(b.max.x) + ", " + F(b.max.z) + "],\n" +
            "  \"center\": [" + F(b.center.x) + ", " + F(b.center.z) + "],\n" +
            "  \"size\": [" + F(b.size.x) + ", " + F(b.size.z) + "]\n}\n");

        Debug.Log("[ExportWCourseForMjlab] Wrote " + tiles.Count + " tiles + OBJs to " + OutDir +
                  " (scene " + scene.path + ")");
    }

    private static Matrix4x4 ScaleMatrix(float s)
    {
        return Matrix4x4.Scale(new Vector3(s, s, s));
    }

    private static string PrefabKind(GameObject go)
    {
        var root = PrefabUtility.GetNearestPrefabInstanceRoot(go);
        if (root == null) return null;
        string path = PrefabUtility.GetPrefabAssetPathOfNearestInstanceRoot(root);
        if (string.IsNullOrEmpty(path)) return null;
        string name = Path.GetFileNameWithoutExtension(path);
        if (name == "Track_Straight" || name == "Track_Curve_A" || name == "Track_Curve_A_Flipped")
            return name;
        return null;
    }

    private static void WriteObj(string path, List<CombineInstance> pieces)
    {
        if (pieces.Count == 0) return;
        var mesh = new Mesh { indexFormat = UnityEngine.Rendering.IndexFormat.UInt32 };
        mesh.CombineMeshes(pieces.ToArray(), true, true);
        var sb = new StringBuilder();
        sb.AppendLine("# exported by ExportWCourseForMjlab");
        foreach (var v in mesh.vertices)
            sb.AppendLine("v " + F(v.x) + " " + F(v.y) + " " + F(v.z));
        foreach (var n in mesh.normals)
            sb.AppendLine("vn " + F(n.x) + " " + F(n.y) + " " + F(n.z));
        var uvs = mesh.uv;
        if (uvs != null && uvs.Length == mesh.vertexCount)
        {
            foreach (var uv in uvs)
                sb.AppendLine("vt " + F(uv.x) + " " + F(uv.y));
        }
        int[] tris = mesh.triangles;
        bool hasUv = uvs != null && uvs.Length == mesh.vertexCount;
        bool hasN = mesh.normals != null && mesh.normals.Length == mesh.vertexCount;
        for (int i = 0; i < tris.Length; i += 3)
        {
            int a = tris[i] + 1, b = tris[i + 1] + 1, c = tris[i + 2] + 1;
            if (hasUv && hasN)
                sb.AppendLine("f " + a + "/" + a + "/" + a + " " + b + "/" + b + "/" + b + " " + c + "/" + c + "/" + c);
            else if (hasN)
                sb.AppendLine("f " + a + "//" + a + " " + b + "//" + b + " " + c + "//" + c);
            else
                sb.AppendLine("f " + a + " " + b + " " + c);
        }
        File.WriteAllText(path, sb.ToString());
        UnityEngine.Object.DestroyImmediate(mesh);
        Debug.Log("[ExportWCourseForMjlab] " + path + " (" + pieces.Count + " submeshes)");
    }

    private static string F(float v) => v.ToString("G9", CultureInfo.InvariantCulture);

    private class TileRec
    {
        public Transform root;
        public string kind;
        public Vector3 pos;
        public Quaternion rot;
        public Vector3 scale;
    }
}
