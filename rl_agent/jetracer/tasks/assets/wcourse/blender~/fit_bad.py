"""Find a kind and yaw that puts the four stray curves on the goal path."""
import json
import math
from pathlib import Path

ROOT = Path(r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse")
cl = json.loads((ROOT / "centerline.json").read_text(encoding="utf-8"))["centerline_local_m"]
shift = json.loads((ROOT / "goals.json").read_text(encoding="utf-8"))["origin_shift_m"]
path = [(p[0] + shift[0], p[1] + shift[1]) for p in cl]
tiles = json.loads((ROOT / "tiles_si.json").read_text(encoding="utf-8"))["tiles"]


def rot(yaw, x, y):
    c, s = math.cos(yaw), math.sin(yaw)
    return (c * x - s * y, s * x + c * y)


def arc(cx, cy, radius, a0, a1, n=24):
    return [
        (
            cx + radius * math.cos(a0 + (a1 - a0) * i / (n - 1)),
            cy + radius * math.sin(a0 + (a1 - a0) * i / (n - 1)),
        )
        for i in range(n)
    ]


kinds = {
    "Track_Curve_A": arc(2.2727, 0.0, 1.7045, math.pi, math.pi / 2),
    "Track_Curve_A_Flipped": arc(-2.2727, 0.0, 1.7045, 0.0, math.pi / 2),
}


def dist(sx, sy):
    return min(math.hypot(sx - px, sy - py) for px, py in path)


for idx in (0, 1, 6, 19):
    tile = tiles[idx]
    ox, oy = tile["pos"][0], tile["pos"][1]
    best = None
    for kind, local in kinds.items():
        for step in range(72):
            yaw = step * math.pi / 36.0
            dists = []
            for lx, ly in local:
                wx, wy = rot(yaw, lx, ly)
                dists.append(dist(wx + ox, wy + oy))
            worst = max(dists)
            mean = sum(dists) / len(dists)
            key = (worst < 0.45, -worst, -mean)
            if best is None or key > best[0]:
                best = (key, kind, yaw, worst, mean)
    _, kind, yaw, worst, mean = best
    print(
        f"{idx:02d} file {tile['kind']} unity {tile['yaw']:.2f} -> {kind} yaw {math.degrees(yaw):6.1f}  "
        f"worst {worst:.2f} mean {mean:.2f}"
    )
