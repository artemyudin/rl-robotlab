"""Rebuild W-course centerline from ordered Goal-1..N (Unity gate sequence).

Nearest-neighbour tile walking produced a messy corridor. Goals are already
ordered around the lap, so densifying Goal-i → Goal-i+1 matches the Unity path.
Also writes an ASCII preview and updates centerline.json.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent


def main() -> None:
    goals = json.loads((HERE / "goals.json").read_text(encoding="utf-8"))["goals"]
    goals = sorted(goals, key=lambda g: int(g["index"]))
    pts = np.array([g["pos_local_m"][:2] for g in goals], dtype=np.float64)

    dense: list[np.ndarray] = []
    n = len(pts)
    for i in range(n):
        p0 = pts[i]
        p1 = pts[(i + 1) % n]
        seg = float(np.linalg.norm(p1 - p0))
        steps = max(1, int(math.ceil(seg / 0.04)))
        for s in range(steps):
            dense.append(p0 + (s / steps) * (p1 - p0))
    centerline = np.stack(dense, axis=0)

    pad = 0.8
    mins = centerline.min(axis=0) - pad
    maxs = centerline.max(axis=0) + pad
    # Goals were already in patch-local coords from extract_goals (shifted).
    # Re-anchor so the terrain size matches the goal loop tightly.
    local = centerline - mins
    goals_local = []
    for g in goals:
        q = dict(g)
        p = np.array(g["pos_local_m"][:2], dtype=np.float64) - mins
        q["pos_local_m"] = [round(float(p[0]), 4), round(float(p[1]), 4), 0.0]
        goals_local.append(q)

    size = (float(maxs[0] - mins[0]), float(maxs[1] - mins[1]))
    # Spawn near Goal-1, slightly before it along the reverse of travel to Goal-2.
    g0 = np.array(goals_local[0]["pos_local_m"][:2])
    g1 = np.array(goals_local[1]["pos_local_m"][:2])
    tang = g1 - g0
    tang = tang / max(float(np.linalg.norm(tang)), 1e-6)
    spawn = g0 - 0.35 * tang

    # Previous origin_shift in goals.json already baked into pos_local_m.
    # Keep cumulative shift for mesh placement: old_shift + mins.
    old = json.loads((HERE / "centerline.json").read_text(encoding="utf-8"))
    old_shift = np.asarray(old.get("origin_shift_m", [0.0, 0.0]), dtype=np.float64)
    new_shift = old_shift + mins

    payload = {
        "source": "goals.json Goal-1..N ordered densify (Unity gate sequence)",
        "size_m": list(size),
        "origin_shift_m": new_shift.tolist(),
        "spawn_local_m": [float(spawn[0]), float(spawn[1]), 0.0],
        "goal_count": len(goals_local),
        "centerline_local_m": local.tolist(),
    }
    (HERE / "centerline.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    goals_doc = json.loads((HERE / "goals.json").read_text(encoding="utf-8"))
    goals_doc["origin_shift_m"] = new_shift.tolist()
    goals_doc["goals"] = goals_local
    (HERE / "goals.json").write_text(json.dumps(goals_doc, indent=2) + "\n", encoding="utf-8")

    # ASCII preview
    step = max(1, len(local) // 160)
    p = local[::step]
    xmin, ymin = p.min(0)
    xmax, ymax = p.max(0)
    W, H = 64, 36
    grid = [[" "] * W for _ in range(H)]
    for x, y in p:
        ix = int((x - xmin) / (xmax - xmin + 1e-9) * (W - 1))
        iy = int((y - ymin) / (ymax - ymin + 1e-9) * (H - 1))
        grid[H - 1 - iy][ix] = "*"
    sx, sy = spawn
    ix = int((sx - xmin) / (xmax - xmin + 1e-9) * (W - 1))
    iy = int((sy - ymin) / (ymax - ymin + 1e-9) * (H - 1))
    grid[H - 1 - iy][ix] = "S"
    print(f"size={size[0]:.2f}x{size[1]:.2f}m  samples={len(local)}  goals={len(goals_local)}")
    print("\n".join("".join(r) for r in grid))


if __name__ == "__main__":
    main()
