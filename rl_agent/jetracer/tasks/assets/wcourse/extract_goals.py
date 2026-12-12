"""Extract Goal-N world poses from w-course-jetracer.unity into goals.json (SI)."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[5] / "unity6.6" / "Assets"
SCENE = ROOT / "Scenes" / "w-course-jetracer.unity"
GOAL_PREFAB = ROOT / "Scenes" / "Goal.prefab"
OUT = Path(__file__).with_name("goals.json")
CENTERLINE = Path(__file__).with_name("centerline.json")
SCALE = 17.6


def qmul(q1, q2):
    x1, y1, z1, w1 = q1
    x2, y2, z2, w2 = q2
    return np.array(
        [
            w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
            w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
            w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
        ]
    )


def qrot(q, v):
    x, y, z, w = q
    qv = np.array([x, y, z])
    uv = np.cross(qv, v)
    uuv = np.cross(qv, uv)
    return v + 2 * w * uv + 2 * uuv


def prefab_root_transform(prefab_path: Path) -> str:
    text = prefab_path.read_text(encoding="utf-8", errors="replace")
    for m in re.finditer(r"^--- !u!4 &(\d+)\nTransform:\n(.*?)(?=^--- |\Z)", text, re.M | re.S):
        if re.search(r"m_Father: \{fileID: 0\}", m.group(2)):
            return m.group(1)
    raise RuntimeError(f"no root transform in {prefab_path}")


def vec3(body: str, key: str, default=(0.0, 0.0, 0.0)):
    mm = re.search(rf"{key}: \{{x: ([^,]+), y: ([^,]+), z: ([^}}]+)\}}", body)
    if not mm:
        return list(default)
    return [float(mm.group(i)) for i in (1, 2, 3)]


def quat(body: str, key: str, default=(0.0, 0.0, 0.0, 1.0)):
    mm = re.search(rf"{key}: \{{x: ([^,]+), y: ([^,]+), z: ([^,]+), w: ([^}}]+)\}}", body)
    if not mm:
        return list(default)
    return [float(mm.group(i)) for i in (1, 2, 3, 4)]


def main() -> None:
    scene = SCENE.read_text(encoding="utf-8", errors="replace")
    meta = GOAL_PREFAB.with_suffix(GOAL_PREFAB.suffix + ".meta").read_text(encoding="utf-8")
    guid = re.search(r"^guid: ([a-f0-9]+)", meta, re.M).group(1)
    root_tf = prefab_root_transform(GOAL_PREFAB)

    transforms: dict[str, dict] = {}
    for m in re.finditer(r"^--- !u!4 &(\d+)\nTransform:\n(.*?)(?=^--- |\Z)", scene, re.M | re.S):
        body = m.group(2)
        father_m = re.search(r"m_Father: \{fileID: (\d+)\}", body)
        go_m = re.search(r"m_GameObject: \{fileID: (\d+)\}", body)
        transforms[m.group(1)] = {
            "father": father_m.group(1) if father_m else None,
            "pos": vec3(body, "m_LocalPosition"),
            "rot": quat(body, "m_LocalRotation"),
            "scale": vec3(body, "m_LocalScale", (1.0, 1.0, 1.0)),
            "go": go_m.group(1) if go_m else None,
        }

    def world_of(tid: str):
        chain = []
        cur = tid
        seen = set()
        while cur and cur != "0" and cur not in seen and cur in transforms:
            seen.add(cur)
            chain.append(transforms[cur])
            cur = transforms[cur]["father"]
        pos = np.zeros(3)
        rot = np.array([0.0, 0.0, 0.0, 1.0])
        scale = np.ones(3)
        for t in reversed(chain):
            lp, lr, ls = np.array(t["pos"]), np.array(t["rot"]), np.array(t["scale"])
            pos = qrot(rot, scale * lp) + pos
            rot = qmul(rot, lr)
            scale = scale * ls
        return pos, rot, scale

    blocks = re.split(r"^--- !u!1001 &", scene, flags=re.M)[1:]
    goals = []
    for b in blocks:
        if f"guid: {guid}" not in b:
            continue
        name_m = re.search(r"propertyPath: m_Name\n\s+value: (Goal-\d+)", b)
        if not name_m:
            continue
        parent = None
        pm = re.search(r"m_TransformParent: \{fileID: (\d+)\}", b)
        if pm:
            parent = pm.group(1)
        props = {}
        for mm in re.finditer(
            rf"- target: \{{fileID: {root_tf}, guid: {guid}, type: 3\}}\n"
            r"\s+propertyPath: ([^\n]+)\n\s+value: ([^\n]+)",
            b,
        ):
            props[mm.group(1)] = mm.group(2).strip()

        def f(key, default):
            return float(props.get(key, default))

        lp = np.array([f("m_LocalPosition.x", 0), f("m_LocalPosition.y", 0), f("m_LocalPosition.z", 0)])
        lr = np.array(
            [
                f("m_LocalRotation.x", 0),
                f("m_LocalRotation.y", 0),
                f("m_LocalRotation.z", 0),
                f("m_LocalRotation.w", 1),
            ]
        )
        ls = np.array([f("m_LocalScale.x", 1), f("m_LocalScale.y", 1), f("m_LocalScale.z", 1)])
        if parent:
            pp, pr, ps = world_of(parent)
            wp = qrot(pr, ps * lp) + pp
            wr = qmul(pr, lr)
            ws = ps * ls
        else:
            wp, wr, ws = lp, lr, ls
        idx = int(name_m.group(1).split("-")[1])
        yaw = 2.0 * math.atan2(float(wr[1]), float(wr[3]))
        goals.append(
            {
                "index": idx,
                "name": name_m.group(1),
                "unity_pos": [round(float(x), 4) for x in wp],
                "unity_yaw_deg": round(math.degrees(yaw), 2),
                "scale": [round(float(x), 4) for x in ws],
            }
        )

    goals.sort(key=lambda g: g["index"])
    shift = np.zeros(2)
    if CENTERLINE.is_file():
        shift = np.asarray(json.loads(CENTERLINE.read_text(encoding="utf-8"))["origin_shift_m"], dtype=np.float64)

    out_goals = []
    for g in goals:
        ux, uy, uz = g["unity_pos"]
        # Unity XYZ Y-up → MuJoCo XZY, ÷SCALE, then patch-local shift
        mx = ux / SCALE - float(shift[0])
        my = uz / SCALE - float(shift[1])
        yaw = math.radians(g["unity_yaw_deg"])
        # Gate spans the road (Unity Goal scale.x often ~corridor); use SI corridor.
        half_width = 0.55  # ~half of UNITY_WCOURSE_CORRIDOR_M
        out_goals.append(
            {
                "index": g["index"],
                "name": g["name"],
                "pos_local_m": [round(mx, 4), round(my, 4), 0.0],
                "yaw": round(yaw, 6),
                "half_width_m": half_width,
                "unity_pos": g["unity_pos"],
                "unity_yaw_deg": g["unity_yaw_deg"],
            }
        )

    payload = {
        "source_scene": "unity6.6/Assets/Scenes/w-course-jetracer.unity",
        "sim_units_per_meter": SCALE,
        "origin_shift_m": shift.tolist(),
        "count": len(out_goals),
        "goals": out_goals,
    }
    OUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT}  goals={len(out_goals)}  indices={out_goals[0]['index']}..{out_goals[-1]['index']}")
    xs = [g["pos_local_m"][0] for g in out_goals]
    ys = [g["pos_local_m"][1] for g in out_goals]
    print(f"bbox local x[{min(xs):.2f},{max(xs):.2f}] y[{min(ys):.2f},{max(ys):.2f}]")


if __name__ == "__main__":
    main()
