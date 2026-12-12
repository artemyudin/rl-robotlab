"""Convert Race Track Construction Kit FBX tiles to MuJoCo OBJ (SI meters).

Kit FBX roots are authored at scale 0.01 (cm → m). We take Road/Curb/Rail
meshes only, multiply by 0.01, map Unity Y-up → MuJoCo Z-up, divide by the
JetRacer sim scale 17.6, and write one OBJ per tile kind.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import ufbx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
FBX_DIR = REPO / "unity6.6" / "Assets" / "Race_Track_Construction_Kit" / "FBX"
KINDS = ("Track_Straight", "Track_Curve_A", "Track_Curve_A_Flipped")
SCALE = 17.6
FBX_ROOT_SCALE = 0.01  # Unity FBX import scale on Track_* roots
KEEP_PREFIXES = ("Road", "Curb", "Carb", "Rail")
OUT_LOG = HERE / "_convert_log.txt"


def unity_local_to_mujoco(points: np.ndarray) -> np.ndarray:
    """Unity local metres (x,y,z) Y-up → MuJoCo (x,z,y) Z-up / JetRacer SCALE."""
    out = np.empty_like(points)
    out[:, 0] = points[:, 0] / SCALE
    out[:, 1] = points[:, 2] / SCALE
    out[:, 2] = points[:, 1] / SCALE
    return out


def export_kind(kind: str) -> dict:
    scene = ufbx.load_file(str(FBX_DIR / f"{kind}.fbx"))
    verts: list[np.ndarray] = []
    faces: list[list[int]] = []
    base = 0
    mesh_names: list[str] = []

    for node in scene.nodes:
        name = node.name or ""
        if node.mesh is None:
            continue
        if not any(name.startswith(p) for p in KEEP_PREFIXES):
            continue
        mesh = node.mesh
        if mesh.num_vertices < 3 or mesh.num_faces < 1:
            continue
        local_m = np.array(
            [[v.x, v.y, v.z] for v in mesh.vertices], dtype=np.float64
        ) * FBX_ROOT_SCALE
        verts.append(unity_local_to_mujoco(local_m))
        mesh_names.append(name)
        for face in mesh.faces:
            idxs = [face.index_begin + i for i in range(face.num_indices)]
            vis = [int(mesh.vertex_indices[i]) for i in idxs]
            for i in range(1, len(vis) - 1):
                faces.append([base + vis[0], base + vis[i], base + vis[i + 1]])
        base += len(local_m)

    if not verts:
        raise RuntimeError(f"no Road/Curb/Rail meshes in {kind}.fbx")

    all_v = np.concatenate(verts, axis=0)
    obj = HERE / f"{kind}.obj"
    lines = [
        f"# {kind} Road/Curb/Rail; FBX*{FBX_ROOT_SCALE}; SI m; MuJoCo Z-up",
    ]
    for x, y, z in all_v:
        lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
    for a, b, c in faces:
        lines.append(f"f {a + 1} {b + 1} {c + 1}")
    obj.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "kind": kind,
        "obj": obj.name,
        "vertices": int(len(all_v)),
        "faces": int(len(faces)),
        "submeshes": mesh_names,
        "bbox_min": all_v.min(axis=0).tolist(),
        "bbox_max": all_v.max(axis=0).tolist(),
    }


def main() -> None:
    lines: list[str] = []
    metas = []
    for kind in KINDS:
        m = export_kind(kind)
        metas.append(m)
        bb = np.array(m["bbox_max"]) - np.array(m["bbox_min"])
        msg = (
            f"{m['kind']}: {m['vertices']} verts, {m['faces']} faces, "
            f"size_m={np.round(bb, 3).tolist()} parts={m['submeshes']} -> {m['obj']}"
        )
        lines.append(msg)
        print(msg, flush=True)

    meta = {
        "sim_units_per_meter": SCALE,
        "fbx_root_scale": FBX_ROOT_SCALE,
        "axis": "unity_xyz_yup * 0.01 -> mujoco_xzy_zup / SCALE",
        "source": str(FBX_DIR.relative_to(REPO)).replace("\\", "/"),
        "meshes": metas,
    }
    (HERE / "meshes_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    OUT_LOG.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
