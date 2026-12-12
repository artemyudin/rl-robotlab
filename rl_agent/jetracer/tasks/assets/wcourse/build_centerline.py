"""Build a closed W-course centerline (SI meters) from tiles.json road tiles.

Orders tile centres into a loop by nearest-neighbour walking, then densifies.
Writes centerline.json used by WCourseTerrainCfg.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SCALE = 17.6


def main() -> None:
    raw = json.loads((HERE / "tiles.json").read_text(encoding="utf-8"))
    tiles = [t for t in raw["tiles"] if min(t["scale"]) > 0.5]
    # Unity XZ → MuJoCo XY (x, z)
    pts = np.array([[t["pos"][0] / SCALE, t["pos"][2] / SCALE] for t in tiles], dtype=np.float64)
    kinds = [t["kind"] for t in tiles]

    # Start at the southern-most point on the long right straight (max x, min z).
    start = int(np.lexsort((pts[:, 1], -pts[:, 0]))[0])
    order = [start]
    used = {start}
    while len(order) < len(pts):
        last = pts[order[-1]]
        dists = np.linalg.norm(pts - last, axis=1)
        dists[list(used)] = np.inf
        nxt = int(np.argmin(dists))
        order.append(nxt)
        used.add(nxt)

    ordered = pts[order]
    ordered_kinds = [kinds[i] for i in order]

    # Densify ~0.05 m along the closed polyline.
    dense: list[np.ndarray] = []
    n = len(ordered)
    for i in range(n):
        p0 = ordered[i]
        p1 = ordered[(i + 1) % n]
        seg = float(np.linalg.norm(p1 - p0))
        steps = max(1, int(math.ceil(seg / 0.05)))
        for s in range(steps):
            dense.append(p0 + (s / steps) * (p1 - p0))
    centerline = np.stack(dense, axis=0)

    # Shift so min corner is near origin with a small pad (mjlab patch local frame).
    pad = 0.6
    mins = centerline.min(axis=0) - pad
    maxs = centerline.max(axis=0) + pad
    local = centerline - mins
    size = (float(maxs[0] - mins[0]), float(maxs[1] - mins[1]))

    # Spawn: mid of the longest near-axis-aligned straight (right edge, max x).
    # Approximate: highest-x quantile of the ordered tile centres.
    right = ordered[ordered[:, 0] >= np.quantile(ordered[:, 0], 0.75)]
    spawn_xz = right[np.argmin(right[:, 1])]  # south end of right straight
    spawn_local = spawn_xz - mins

    payload = {
        "source": "tiles.json (road tiles scale≈1, Unity XZ → MuJoCo XY, ÷17.6)",
        "size_m": list(size),
        "origin_shift_m": mins.tolist(),
        "spawn_local_m": [float(spawn_local[0]), float(spawn_local[1]), 0.0],
        "tile_order_kinds": ordered_kinds,
        "centerline_local_m": local.tolist(),
    }
    out = HERE / "centerline.json"
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(
        f"wrote {out}  tiles={len(tiles)}  samples={len(local)}  "
        f"size={size[0]:.2f}x{size[1]:.2f}m  span_raw={(pts.max(0)-pts.min(0)).tolist()}"
    )


if __name__ == "__main__":
    main()
