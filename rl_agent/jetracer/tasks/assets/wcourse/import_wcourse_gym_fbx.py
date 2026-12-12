"""Import ``wcourse-gym.fbx`` into MuJoCo SI assets for the W-course gym.

Reads Gen_Road / Gen_Curb_* / Gen_Goal-1..N / Gen_Grass_* from the Blender
export (Y-up, bake_space_transform), writes:

- textured ``gym_road.obj`` / ``gym_curb_l.obj`` / ``gym_curb_r.obj`` (+ UVs)
- ``gym_grass.obj`` (merged grass tiles)
- ``textures/*.png`` extracted from the FBX
- ``goals.json``, ``centerline.json``, updates ``layout.json``

Run: ``py -3.10 import_wcourse_gym_fbx.py`` (needs ``ufbx``, ``Pillow``).
"""
from __future__ import annotations

import io
import json
import math
import re
from pathlib import Path

import numpy as np
import ufbx

HERE = Path(__file__).resolve().parent
FBX = HERE / "wcourse-gym.fbx"
TEX_DIR = HERE / "textures"
SCALE_NOTE = 17.6
PAD_M = 0.8
HALF_WIDTH_M = 0.40
GOAL_RE = re.compile(r"^Gen_Goal-(\d+)")
GRASS_RE = re.compile(r"^Gen_Grass_")


def fbx_yup_to_mujoco(points: np.ndarray) -> np.ndarray:
    """FBX Y-up (x,y,z) → MuJoCo Z-up (x,z,y). Odd permutation — reverse faces."""
    out = np.empty_like(points)
    out[:, 0] = points[:, 0]
    out[:, 1] = points[:, 2]
    out[:, 2] = points[:, 1]
    return out


def reverse_faces(faces: list[list[int]]) -> list[list[int]]:
    return [[a, c, b] for a, b, c in faces]


def save_png(raw: bytes, dest: Path) -> Path:
    """Write embedded bytes as PNG (pass-through PNG, convert TIFF via Pillow)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        dest.write_bytes(raw)
        return dest
    from PIL import Image

    img = Image.open(io.BytesIO(raw))
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    img.save(dest, format="PNG")
    return dest


def extract_textures(scene) -> dict[str, Path]:
    """Map logical names → PNG paths under textures/."""
    out: dict[str, Path] = {}
    for tex in scene.textures:
        raw = bytes(tex.content) if tex.content else b""
        if not raw:
            continue
        fname = Path(str(tex.filename or "tex")).name
        key = fname
        if "Curb" in fname:
            key = "curb"
            dest = TEX_DIR / "curb.png"
        elif "Grass" in fname:
            key = "grass"
            dest = TEX_DIR / "grass.png"
        elif "Asphalt" in fname or "Gen_Asphalt" in fname:
            key = "asphalt"
            dest = TEX_DIR / "asphalt.png"
        else:
            dest = TEX_DIR / (Path(fname).stem + ".png")
        save_png(raw, dest)
        out[key] = dest
        print(f"texture {key} -> {dest.name} ({len(raw)} bytes)", flush=True)
    return out


def mesh_with_uvs(node) -> tuple[np.ndarray, list[list[int]], np.ndarray, list[list[int]]]:
    """Return verts, tri faces, uv values, and per-tri uv index triples (same order as faces)."""
    mesh = node.mesh
    verts = np.array([[v.x, v.y, v.z] for v in mesh.vertices], dtype=np.float64)
    uv_set = mesh.uv_sets[0] if mesh.uv_sets else None
    uv_vals = (
        np.array([[u.x, u.y] for u in uv_set.vertex_uv.values], dtype=np.float64)
        if uv_set is not None
        else np.zeros((1, 2), dtype=np.float64)
    )
    uv_indices = list(uv_set.vertex_uv.indices) if uv_set is not None else []

    faces: list[list[int]] = []
    face_uvs: list[list[int]] = []
    for face in mesh.faces:
        begin = face.index_begin
        n = face.num_indices
        vis = [int(mesh.vertex_indices[begin + i]) for i in range(n)]
        uis = [int(uv_indices[begin + i]) for i in range(n)] if uv_indices else [0] * n
        for i in range(1, len(vis) - 1):
            faces.append([vis[0], vis[i], vis[i + 1]])
            face_uvs.append([uis[0], uis[i], uis[i + 1]])
    return verts, faces, uv_vals, face_uvs


def write_obj(
    path: Path,
    verts: np.ndarray,
    faces: list[list[int]],
    uvs: np.ndarray,
    face_uvs: list[list[int]],
    *,
    comment: str,
    mtl_name: str | None,
    mtl_lib: str | None,
) -> None:
    lines = [f"# {comment}"]
    if mtl_lib:
        lines.append(f"mtllib {mtl_lib}")
    for x, y, z in verts:
        lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
    for u, v in uvs:
        lines.append(f"vt {u:.6f} {v:.6f}")
    if mtl_name:
        lines.append(f"usemtl {mtl_name}")
    for (a, b, c), (ua, ub, uc) in zip(faces, face_uvs):
        lines.append(f"f {a + 1}/{ua + 1} {b + 1}/{ub + 1} {c + 1}/{uc + 1}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_mtl(path: Path, materials: dict[str, Path]) -> None:
    lines = ["# wcourse-gym materials"]
    for name, tex in materials.items():
        lines += [
            f"newmtl {name}",
            "Ka 1 1 1",
            "Kd 1 1 1",
            f"map_Kd textures/{tex.name}",
            "",
        ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def transform_mesh(
    node,
    mins: np.ndarray,
) -> tuple[np.ndarray, list[list[int]], np.ndarray, list[list[int]]]:
    verts, faces, uvs, face_uvs = mesh_with_uvs(node)
    # Apply node local translation for goals/grass that aren't baked; road/curbs are baked.
    lt = node.local_transform
    t = np.array([lt.translation.x, lt.translation.y, lt.translation.z], dtype=np.float64)
    s = np.array([lt.scale.x, lt.scale.y, lt.scale.z], dtype=np.float64)
    # If verts are near origin and translation is large, bake translation (grass planes).
    if np.linalg.norm(verts[:, [0, 2]].mean(axis=0)) < 0.05 and np.linalg.norm(t[[0, 2]]) > 0.05:
        verts = verts * s + t
    verts = fbx_yup_to_mujoco(verts)
    verts[:, 0] -= mins[0]
    verts[:, 1] -= mins[1]
    faces = reverse_faces(faces)
    face_uvs = reverse_faces(face_uvs)
    return verts, faces, uvs, face_uvs


def main() -> None:
    scene = ufbx.load_file(str(FBX))
    tex_paths = extract_textures(scene)

    nodes: dict[str, object] = {}
    goals_raw: list[dict] = []
    grass_nodes = []
    for node in scene.nodes:
        name = (node.name or "").split(".")[0]
        if node.mesh is None:
            continue
        if name in ("Gen_Road", "Gen_Curb_L", "Gen_Curb_R"):
            nodes[name] = node
        elif GOAL_RE.match(name):
            lt = node.local_transform
            q = lt.rotation
            yaw_y = 2.0 * math.atan2(float(q.y), float(q.w))
            fx, fy, fz = float(lt.translation.x), float(lt.translation.y), float(lt.translation.z)
            goals_raw.append(
                {
                    "index": int(GOAL_RE.match(name).group(1)),
                    "name": f"Goal-{GOAL_RE.match(name).group(1)}",
                    "pos_fbx_yup": [fx, fy, fz],
                    "pos_mujoco": [fx, fz, fy],
                    "yaw": yaw_y,
                    "half_width_m": HALF_WIDTH_M,
                }
            )
        elif GRASS_RE.match(name):
            grass_nodes.append(node)

    for required in ("Gen_Road", "Gen_Curb_L", "Gen_Curb_R"):
        if required not in nodes:
            raise RuntimeError(f"FBX missing {required}")
    if len(goals_raw) < 2:
        raise RuntimeError(f"expected Gen_Goal-*, found {len(goals_raw)}")

    goals_raw.sort(key=lambda g: g["index"])

    # First pass: bbox in MuJoCo XY from road/curbs/goals (pre-shift).
    def world_xy(node):
        v, _, _, _ = mesh_with_uvs(node)
        lt = node.local_transform
        t = np.array([lt.translation.x, lt.translation.y, lt.translation.z])
        s = np.array([lt.scale.x, lt.scale.y, lt.scale.z])
        if np.linalg.norm(v[:, [0, 2]].mean(0)) < 0.05 and np.linalg.norm(t[[0, 2]]) > 0.05:
            v = v * s + t
        m = fbx_yup_to_mujoco(v)
        return m[:, :2]

    goal_xy = np.array([[g["pos_mujoco"][0], g["pos_mujoco"][1]] for g in goals_raw], dtype=np.float64)
    all_xy = np.concatenate(
        [world_xy(nodes["Gen_Road"]), world_xy(nodes["Gen_Curb_L"]), world_xy(nodes["Gen_Curb_R"]), goal_xy],
        axis=0,
    )
    mins = all_xy.min(axis=0) - PAD_M
    size = all_xy.max(axis=0) - mins

    meshes = {}
    for name, mtl in (
        ("Gen_Road", "asphalt"),
        ("Gen_Curb_L", "curb"),
        ("Gen_Curb_R", "curb"),
    ):
        meshes[name] = transform_mesh(nodes[name], mins) + (mtl,)

    # Merge grass tiles into one OBJ.
    g_verts = []
    g_faces: list[list[int]] = []
    g_uvs = []
    g_face_uvs: list[list[int]] = []
    v_base = 0
    uv_base = 0
    for node in grass_nodes:
        verts, faces, uvs, face_uvs = transform_mesh(node, mins)
        g_verts.append(verts)
        g_uvs.append(uvs)
        for f in faces:
            g_faces.append([f[0] + v_base, f[1] + v_base, f[2] + v_base])
        for fu in face_uvs:
            g_face_uvs.append([fu[0] + uv_base, fu[1] + uv_base, fu[2] + uv_base])
        v_base += len(verts)
        uv_base += len(uvs)
    if g_verts:
        grass = (
            np.concatenate(g_verts, axis=0),
            g_faces,
            np.concatenate(g_uvs, axis=0),
            g_face_uvs,
            "grass",
        )
    else:
        grass = None

    mtl_map = {}
    if "asphalt" in tex_paths:
        mtl_map["asphalt"] = tex_paths["asphalt"]
    if "curb" in tex_paths:
        mtl_map["curb"] = tex_paths["curb"]
    if "grass" in tex_paths:
        mtl_map["grass"] = tex_paths["grass"]
    write_mtl(HERE / "gym.mtl", mtl_map)

    write_obj(
        HERE / "gym_road.obj",
        meshes["Gen_Road"][0],
        meshes["Gen_Road"][1],
        meshes["Gen_Road"][2],
        meshes["Gen_Road"][3],
        comment="wcourse-gym.fbx Gen_Road textured; Y-up→Z-up; patch-local",
        mtl_name="asphalt",
        mtl_lib="gym.mtl",
    )
    write_obj(
        HERE / "gym_curb_l.obj",
        meshes["Gen_Curb_L"][0],
        meshes["Gen_Curb_L"][1],
        meshes["Gen_Curb_L"][2],
        meshes["Gen_Curb_L"][3],
        comment="wcourse-gym.fbx Gen_Curb_L",
        mtl_name="curb",
        mtl_lib="gym.mtl",
    )
    write_obj(
        HERE / "gym_curb_r.obj",
        meshes["Gen_Curb_R"][0],
        meshes["Gen_Curb_R"][1],
        meshes["Gen_Curb_R"][2],
        meshes["Gen_Curb_R"][3],
        comment="wcourse-gym.fbx Gen_Curb_R",
        mtl_name="curb",
        mtl_lib="gym.mtl",
    )
    if grass is not None:
        write_obj(
            HERE / "gym_grass.obj",
            grass[0],
            grass[1],
            grass[2],
            grass[3],
            comment="wcourse-gym.fbx Gen_Grass_* merged",
            mtl_name="grass",
            mtl_lib="gym.mtl",
        )

    goal_xy_local = goal_xy - mins
    goals_out = []
    for g, xy in zip(goals_raw, goal_xy_local):
        goals_out.append(
            {
                "index": g["index"],
                "name": g["name"],
                "pos_local_m": [round(float(xy[0]), 4), round(float(xy[1]), 4), 0.0],
                "yaw": round(float(g["yaw"]), 6),
                "half_width_m": HALF_WIDTH_M,
                "fbx_pos_yup": [round(x, 4) for x in g["pos_fbx_yup"]],
            }
        )
    (HERE / "goals.json").write_text(
        json.dumps(
            {
                "source_fbx": "rl_agent/jetracer/tasks/assets/wcourse/wcourse-gym.fbx",
                "source_note": "Gen_Goal-1..N + textured Gen_Road/Curbs/Grass from Blender export",
                "sim_units_per_meter": SCALE_NOTE,
                "origin_shift_m": mins.tolist(),
                "count": len(goals_out),
                "goals": goals_out,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    def _centripetal(p0, p1, p2, p3, t, alpha=0.5):
        def _knot(ti, a, b):
            return ti + math.hypot(float(b[0] - a[0]), float(b[1] - a[1])) ** alpha

        t0 = 0.0
        t1 = _knot(t0, p0, p1)
        t2 = _knot(t1, p1, p2)
        t3 = _knot(t2, p2, p3)
        if t2 - t1 < 1e-8:
            return p1
        tt = t1 + (t2 - t1) * t

        def _lerp(a, b, ta, tb):
            den = tb - ta
            if abs(den) < 1e-8:
                return a
            w = (tt - ta) / den
            return a + (b - a) * w

        a1 = _lerp(p0, p1, t0, t1)
        a2 = _lerp(p1, p2, t1, t2)
        a3 = _lerp(p2, p3, t2, t3)
        b1 = _lerp(a1, a2, t0, t2)
        b2 = _lerp(a2, a3, t1, t3)
        return _lerp(b1, b2, t1, t2)

    dense: list[np.ndarray] = []
    n = len(goal_xy_local)
    for i in range(n):
        p0 = goal_xy_local[(i - 1) % n]
        p1 = goal_xy_local[i]
        p2 = goal_xy_local[(i + 1) % n]
        p3 = goal_xy_local[(i + 2) % n]
        chord = float(np.linalg.norm(p2 - p1))
        steps = max(8, int(math.ceil(chord / 0.02)))
        for s in range(steps):
            dense.append(_centripetal(p0, p1, p2, p3, s / steps))
    centerline = np.stack(dense, axis=0)
    g0, g1 = goal_xy_local[0], goal_xy_local[1]
    tang = g1 - g0
    tang = tang / max(float(np.linalg.norm(tang)), 1e-6)
    # Spawn on the centerline just before Goal-1, facing travel toward Goal-2.
    spawn = g0 - 0.25 * tang
    spawn_yaw = float(math.atan2(float(tang[1]), float(tang[0])))
    (HERE / "centerline.json").write_text(
        json.dumps(
            {
                "source": "wcourse-gym.fbx Gen_Goal-1..N centripetal spline",
                "size_m": [float(size[0]), float(size[1])],
                "origin_shift_m": mins.tolist(),
                "spawn_local_m": [float(spawn[0]), float(spawn[1]), 0.03],
                "spawn_yaw_rad": spawn_yaw,
                "goal_count": len(goals_out),
                "centerline_local_m": centerline.tolist(),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    layout_path = HERE / "layout.json"
    layout = json.loads(layout_path.read_text(encoding="utf-8")) if layout_path.is_file() else {}
    layout.update(
        {
            "name": "wCourseJetRacer-gym-fbx",
            "source_fbx": "wcourse-gym.fbx",
            "note": (
                "Textured Blender wcourse-gym.fbx (Gen_Road/Curbs/Grass/Goals). "
                "Analytic goal_reached / goal_time_cost for goal-count-speed-v4."
            ),
            "assets": {
                **(layout.get("assets") or {}),
                "goals": "goals.json",
                "centerline": "centerline.json",
                "gym_road": "gym_road.obj",
                "gym_curb_l": "gym_curb_l.obj",
                "gym_curb_r": "gym_curb_r.obj",
                "gym_grass": "gym_grass.obj",
                "mtl": "gym.mtl",
                "textures": "textures/",
                "source_fbx": "wcourse-gym.fbx",
            },
            "goals": {
                "count": len(goals_out),
                "source": "Gen_Goal-1..41 cylinders in wcourse-gym.fbx",
                "reward_terms": ["goal_reached", "goal_time_cost"],
                "reward_design": "goal-count-speed-v4",
            },
            "si_meters": {
                "patch_size": [float(size[0]), float(size[1])],
                "corridor_width": 0.80,
                "centerline_source": "Gen_Goal-1..41 ordered densify",
                "origin_shift_m": mins.tolist(),
            },
            "mjlab_task": "Mjlab-WCourse-Flat-JetRacer",
        }
    )
    layout_path.write_text(json.dumps(layout, indent=2) + "\n", encoding="utf-8")
    print(
        f"wrote textured OBJs + goals ({len(goals_out)}) size={size[0]:.2f}x{size[1]:.2f}m "
        f"grass_tiles={len(grass_nodes)} textures={list(mtl_map)}",
        flush=True,
    )


if __name__ == "__main__":
    main()
