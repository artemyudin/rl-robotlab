"""Coverage of each formula-placed tile against the goal path."""
import json
import math
from pathlib import Path

ROOT = Path(r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse")
cl = json.loads((ROOT / "centerline.json").read_text(encoding="utf-8"))["centerline_local_m"]
# Shift into the same world frame as tiles_si.
shift = json.loads((ROOT / "goals.json").read_text(encoding="utf-8"))["origin_shift_m"]
pts = [(p[0] + shift[0], p[1] + shift[1]) for p in cl]
n = len(pts)

def heading(i):
    a = pts[i]
    b = pts[(i + 8) % n]
    return math.atan2(b[1] - a[1], b[0] - a[0])

def angdiff(a, b):
    return (a - b + math.pi) % (2 * math.pi) - math.pi

# Walk, marking runs of similar heading.
i = 0
runs = []
while i < n:
    h0 = heading(i)
    j = i
    while j < n and abs(angdiff(heading(j), h0)) < 0.18:
        j += 1
    # length
    length = 0.0
    for k in range(i, min(j, n - 1)):
        length += math.hypot(pts[k + 1][0] - pts[k][0], pts[k + 1][1] - pts[k][1])
    runs.append((i, j, length, math.degrees(h0)))
    if j == i:
        j = i + 1
    i = j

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


def samples(kind):
    if kind == "Track_Straight":
        return [(0.5682, -1.1364 * i / 15) for i in range(16)]
    if kind == "Track_Curve_A":
        return arc(2.2727, 0.0, 1.7045, math.pi, math.pi / 2)
    return arc(-2.2727, 0.0, 1.7045, 0.0, math.pi / 2)


print("TILE COVERAGE")
for idx, tile in enumerate(tiles):
    yaw = -tile["yaw"] + math.pi
    world = []
    for lx, ly in samples(tile["kind"]):
        wx, wy = rot(yaw, lx, ly)
        world.append((wx + tile["pos"][0], wy + tile["pos"][1]))
    near = 0
    worst = 0.0
    for sx, sy in world:
        d = min(math.hypot(sx - px, sy - py) for px, py in pts)
        worst = max(worst, d)
        if d < 0.45:
            near += 1
    print(f"{idx:02d} {tile['kind']:22} {near:2}/{len(world)}  worst {worst:.2f}m")

print("runs", len(runs))
for a, b, length, deg in runs:
    kind = "straight" if length > 0.9 and b - a > 15 else "bend"
    print(f"  {a:4}-{b:4} {kind:8} {length:5.2f}m  heading {deg:6.1f}")
