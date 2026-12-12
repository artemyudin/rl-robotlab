"""World-space road mouths and the gap to the nearest other mouth."""
import json
import math
from pathlib import Path

ROOT = Path(r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse")
tiles = json.loads((ROOT / "tiles_si.json").read_text(encoding="utf-8"))["tiles"]


def rot(yaw, x, y):
    c, s = math.cos(yaw), math.sin(yaw)
    return (c * x - s * y, s * x + c * y)


def mouths(kind):
    if kind == "Track_Straight":
        return [(0.5682, 0.0), (0.5682, -1.1364)]
    if kind == "Track_Curve_A":
        return [(0.5682, 0.0), (2.2727, 1.7045)]
    # Flipped arc recentered by +2.2727 in X: center at origin, radius 1.7045.
    return [(1.7045, 0.0), (0.0, 1.7045)]


world = []
for i, tile in enumerate(tiles):
    yaw = -float(tile["yaw"])
    origin = (-tile["pos"][0], -tile["pos"][1])
    ends = []
    for lx, ly in mouths(tile["kind"]):
        wx, wy = rot(yaw, lx, ly)
        ends.append((wx + origin[0], wy + origin[1]))
    world.append((f"{tile['kind']}_{i:02d}", ends))

listed = {
    "Track_Curve_A_03",
    "Track_Curve_A_Flipped_06",
    "Track_Curve_A_21",
    "Track_Curve_A_15",
    "Track_Curve_A_Flipped_00",
    "Track_Curve_A_Flipped_01",
    "Track_Straight_02",
    "Track_Straight_05",
}

for name, ends in world:
    if name not in listed:
        continue
    print(name)
    for ex, ey in ends:
        best = None
        for on, oends in world:
            if on == name:
                continue
            for ox, oy in oends:
                d = math.hypot(ex - ox, ey - oy)
                if best is None or d < best[0]:
                    best = (d, on, ox - ex, oy - ey)
        print(f"  mouth {ex:7.3f} {ey:7.3f}  -> {best[1]:28} gap {best[0]:.3f}  dx {best[2]:+.3f} dy {best[3]:+.3f}")
