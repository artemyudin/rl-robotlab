"""Extract Track_* root transforms from w-course-jetracer.unity into tiles.json."""
from __future__ import annotations

import collections
import json
import math
import re
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[5] / "unity6.6" / "Assets"
SCENE = ROOT / "Scenes" / "w-course-jetracer.unity"
OUT = Path(__file__).with_name("tiles.json")

KINDS = {
    "Track_Straight": ROOT / "Race_Track_Construction_Kit/Prefabs/Track_Straight.prefab",
    "Track_Curve_A": ROOT / "Race_Track_Construction_Kit/Prefabs/Track_Curve_A.prefab",
    "Track_Curve_A_Flipped": ROOT / "Race_Track_Construction_Kit/Prefabs/Track_Curve_A_Flipped.prefab",
}


def prefab_root_transform(prefab_path: Path) -> str:
    text = prefab_path.read_text(encoding="utf-8", errors="replace")
    for m in re.finditer(r"^--- !u!4 &(\d+)\nTransform:\n(.*?)(?=^--- |\Z)", text, re.M | re.S):
        if re.search(r"m_Father: \{fileID: 0\}", m.group(2)):
            return m.group(1)
    raise RuntimeError(f"no root transform in {prefab_path}")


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


def main() -> None:
    scene = SCENE.read_text(encoding="utf-8", errors="replace")
    guid_to_kind: dict[str, tuple[str, str]] = {}
    for kind, path in KINDS.items():
        meta = path.with_suffix(path.suffix + ".meta").read_text(encoding="utf-8")
        guid = re.search(r"^guid: ([a-f0-9]+)", meta, re.M).group(1)
        root_tf = prefab_root_transform(path)
        guid_to_kind[guid] = (kind, root_tf)
        print(kind, "guid", guid, "rootTF", root_tf)

    def vec3(body: str, key: str, default=(0.0, 0.0, 0.0)) -> list[float]:
        mm = re.search(
            rf"{key}: \{{x: ([^,]+), y: ([^,]+), z: ([^}}]+)\}}", body
        )
        if not mm:
            return list(default)
        return [float(mm.group(i)) for i in (1, 2, 3)]

    def quat(body: str, key: str, default=(0.0, 0.0, 0.0, 1.0)) -> list[float]:
        mm = re.search(
            rf"{key}: \{{x: ([^,]+), y: ([^,]+), z: ([^,]+), w: ([^}}]+)\}}", body
        )
        if not mm:
            return list(default)
        return [float(mm.group(i)) for i in (1, 2, 3, 4)]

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

    gonames = {}
    for m in re.finditer(r"^--- !u!1 &(\d+)\nGameObject:\n(.*?)(?=^--- |\Z)", scene, re.M | re.S):
        nm = re.search(r"m_Name: ([^\n]+)", m.group(2))
        if nm:
            gonames[m.group(1)] = nm.group(1)
    for tid, t in transforms.items():
        t["name"] = gonames.get(t["go"], "")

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
    out = []
    for b in blocks:
        mguid = re.search(r"m_SourcePrefab: \{fileID: 100100000, guid: ([a-f0-9]+)", b)
        if not mguid or mguid.group(1) not in guid_to_kind:
            continue
        kind, root_tf = guid_to_kind[mguid.group(1)]
        parent = None
        pm = re.search(r"m_TransformParent: \{fileID: (\d+)\}", b)
        if pm:
            parent = pm.group(1)
        props = {}
        for mm in re.finditer(
            rf"- target: \{{fileID: {root_tf}, guid: [a-f0-9]+, type: 3\}}\n"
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
            pname = transforms.get(parent, {}).get("name", "")
        else:
            wp, wr, ws = lp, lr, ls
            pname = ""
        yaw = math.degrees(2.0 * math.atan2(float(wr[1]), float(wr[3])))
        out.append(
            {
                "kind": kind,
                "parent": pname,
                "pos": [round(float(x), 4) for x in wp],
                "rot": [round(float(x), 6) for x in wr],
                "scale": [round(float(x), 4) for x in ws],
                "yaw_deg": round(yaw, 2),
            }
        )

    xs = [o["pos"][0] for o in out]
    zs = [o["pos"][2] for o in out]
    ys = [o["pos"][1] for o in out]
    print("count", len(out), collections.Counter(o["kind"] for o in out))
    print("bbox x", min(xs), max(xs), "y", min(ys), max(ys), "z", min(zs), max(zs))
    print("span xz", max(xs) - min(xs), max(zs) - min(zs))
    for o in sorted(out, key=lambda t: (t["pos"][2], t["pos"][0])):
        print(
            f"{o['kind']:22} parent={o['parent']:22} "
            f"pos={o['pos']} yaw={o['yaw_deg']:7.1f} scale={o['scale']}"
        )
    payload = {
        "source_scene": "unity6.6/Assets/Scenes/w-course-jetracer.unity",
        "scale_sim_units_per_m": 17.6,
        "tiles": out,
    }
    OUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
