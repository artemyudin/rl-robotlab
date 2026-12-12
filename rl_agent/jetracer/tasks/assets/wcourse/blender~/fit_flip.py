"""One local correction for every Track_Curve_A_Flipped tile."""
import json
import math
from pathlib import Path

import numpy as np

ROOT = Path(r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse")
cl = json.loads((ROOT / "centerline.json").read_text(encoding="utf-8"))["centerline_local_m"]
shift = json.loads((ROOT / "goals.json").read_text(encoding="utf-8"))["origin_shift_m"]
path = np.array([(p[0] + shift[0], p[1] + shift[1]) for p in cl], dtype=np.float64)[::3]
tiles = json.loads((ROOT / "tiles_si.json").read_text(encoding="utf-8"))["tiles"]
flips = [t for t in tiles if t["kind"] == "Track_Curve_A_Flipped"]


def arc(n=16):
    a = np.linspace(0.0, math.pi / 2, n)
    return np.stack((-2.2727 + 1.7045 * np.cos(a), 0.0 + 1.7045 * np.sin(a)), axis=1)


local = arc()


def apply(yaw, pts):
    c, s = math.cos(yaw), math.sin(yaw)
    x, y = pts[:, 0], pts[:, 1]
    return np.stack((c * x - s * y, s * x + c * y), axis=1)


def score(dx, dy, extra):
    corrected = apply(extra, local) + np.array([dx, dy])
    worsts = []
    for tile in flips:
        yaw = -tile["yaw"] + math.pi
        world = apply(yaw, corrected) + np.array(tile["pos"][:2])
        # min distance of each sample to the path
        d = np.hypot(world[:, None, 0] - path[None, :, 0], world[:, None, 1] - path[None, :, 1]).min(axis=1)
        worsts.append(float(d.max()))
    return max(worsts), sum(worsts) / len(worsts)


best = None
for extra_deg in range(0, 360, 15):
    extra = math.radians(extra_deg)
    for dx in np.linspace(-3.0, 3.0, 25):
        for dy in np.linspace(-3.0, 3.0, 25):
            worst, mean = score(float(dx), float(dy), extra)
            key = (worst, mean)
            if best is None or key < best[0]:
                best = (key, extra_deg, float(dx), float(dy))
print("best worst/mean", best[0], "extra_deg", best[1], "dx", round(best[2], 3), "dy", round(best[3], 3))
