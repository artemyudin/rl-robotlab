"""Score tile poses against the goal racing line and print the gaps."""
import json
import math
from pathlib import Path

ROOT = Path(r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse")
tiles = json.loads((ROOT / "tiles_si.json").read_text(encoding="utf-8"))["tiles"]
gdoc = json.loads((ROOT / "goals.json").read_text(encoding="utf-8"))
shift = gdoc["origin_shift_m"]
goals = [
    (g["name"], g["pos_local_m"][0] + shift[0], g["pos_local_m"][1] + shift[1])
    for g in gdoc["goals"]
]


def rot(yaw, x, y):
    c, s = math.cos(yaw), math.sin(yaw)
    return c * x - s * y, s * x + c * y


def arc(cx, cy, radius, a0, a1, n=8):
    return [
        (
            cx + radius * math.cos(a0 + (a1 - a0) * i / (n - 1)),
            cy + radius * math.sin(a0 + (a1 - a0) * i / (n - 1)),
        )
        for i in range(n)
    ]


local = {
    "Track_Straight": [(0.5682, 0.0), (0.5682, -1.1364)],
    "Track_Curve_A": arc(2.2727, 0.0, 1.7045, math.pi, math.pi / 2, 5),
    "Track_Curve_A_Flipped": arc(-2.2727, 0.0, 1.7045, 0.0, math.pi / 2, 5),
}

def samples_of(kind, n=20):
    if kind == "Track_Straight":
        return [(0.5682, -1.1364 * i / (n - 1)) for i in range(n)]
    if kind == "Track_Curve_A":
        return arc(2.2727, 0.0, 1.7045, math.pi, math.pi / 2, n)
    return arc(-2.2727, 0.0, 1.7045, 0.0, math.pi / 2, n)


print("PER TILE best kind/yaw for nearby goals")
for idx, tile in enumerate(tiles):
    ox, oy = tile["pos"][0], tile["pos"][1]
    near = [(n, x, y) for n, x, y in goals if math.hypot(x - ox, y - oy) < 2.6]
    if not near:
        print(f"{idx:02d} no nearby goals")
        continue
    kinds = ("Track_Straight",) if tile["kind"] == "Track_Straight" else ("Track_Curve_A", "Track_Curve_A_Flipped")
    best = None
    for kind in kinds:
        for yaw in (0.0, math.pi / 2, math.pi, -math.pi / 2):
            pts = []
            for lx, ly in samples_of(kind):
                wx, wy = rot(yaw, lx, ly)
                pts.append((wx + ox, wy + oy))
            dists = [min(math.hypot(x - sx, y - sy) for sx, sy in pts) for _, x, y in near]
            # How many of this tile's samples lie on the global goal path.
            on_path = 0
            for sx, sy in pts[::2]:
                if min(math.hypot(sx - x, sy - y) for _, x, y in goals) < 0.45:
                    on_path += 1
            mean = sum(dists) / len(dists)
            key = (on_path, -mean)
            if best is None or key > best[0]:
                best = (key, kind, yaw, mean, on_path, len(near))
    _, kind, yaw, mean, on_path, nnear = best
    formula = -tile["yaw"] + math.pi
    flag = "SAME" if kind == tile["kind"] and abs((yaw - formula + math.pi) % (2 * math.pi) - math.pi) < 0.2 else "CHANGE"
    print(
        f"{idx:02d} {flag} file {tile['kind']:22} {tile['yaw']:.2f} -> {kind:22} yaw {yaw:5.2f}  "
        f"near {nnear} on_path {on_path} mean {mean:.2f} formula {formula:.2f}"
    )

watch = {
    "Goal-1", "Goal-2", "Goal-3", "Goal-4", "Goal-5", "Goal-6", "Goal-7",
    "Goal-14", "Goal-15", "Goal-16", "Goal-17",
    "Goal-32", "Goal-33", "Goal-34", "Goal-35",
}
for idx in (0, 1, 2, 5, 6, 7, 15, 17, 18, 19, 20):
    tile = tiles[idx]
    yaw = -tile["yaw"] + math.pi
    print(f"--- tile {idx:02d} {tile['kind']} yaw {yaw:.2f}")
    for lx, ly in local[tile["kind"]]:
        wx, wy = rot(yaw, lx, ly)
        print(f"    {wx + tile['pos'][0]:7.2f} {wy + tile['pos'][1]:7.2f}")

print("GOALS")
for name, x, y in goals:
    if name in watch:
        print(f"  {name:8} {x:7.2f} {y:7.2f}")
