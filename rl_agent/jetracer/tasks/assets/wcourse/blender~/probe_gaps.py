import math
import bpy

SHIFT = [
    "Track_Curve_A_03",
    "Track_Curve_A_Flipped_06",
    "Track_Curve_A_21",
    "Track_Curve_A_15",
    "Track_Curve_A_Flipped_00",
    "Track_Curve_A_Flipped_01",
    "Track_Straight_02",
    "Track_Straight_05",
]


def road(ob):
    asphalt = [i for i, m in enumerate(ob.data.materials) if m and "Asphalt" in m.name]
    pts = []
    for poly in ob.data.polygons:
        if poly.material_index not in asphalt:
            continue
        for vi in poly.vertices:
            w = ob.matrix_world @ ob.data.vertices[vi].co
            pts.append((w.x, w.y))
    return pts


all_tiles = {}
for ob in bpy.data.objects:
    if ob.name.startswith("Track_") and not ob.name.endswith("_src"):
        all_tiles[ob.name] = road(ob)


def nearest_side(name, pts, side):
    """side +1 looks above the lip, -1 looks below the foot."""
    edge_y = max(p[1] for p in pts) if side > 0 else min(p[1] for p in pts)
    lip = [p for p in pts if abs(p[1] - edge_y) < 0.25]
    best = None
    for on, opts in all_tiles.items():
        if on == name:
            continue
        for ox, oy in opts:
            if side > 0 and oy < edge_y - 0.02:
                continue
            if side < 0 and oy > edge_y + 0.02:
                continue
            for x, y in lip:
                d = math.hypot(x - ox, y - oy)
                if best is None or d < best[0]:
                    best = (d, on, oy - y, ox - x)
    return best


for name in SHIFT:
    pts = all_tiles[name]
    up = nearest_side(name, pts, 1)
    down = nearest_side(name, pts, -1)
    print(
        f"{name:28} UP {up[0]:.3f} -> {up[1]:24} dy {up[2]:+.3f} dx {up[3]:+.3f}"
        f"   DOWN {down[0]:.3f} -> {down[1]:24} dy {down[2]:+.3f} dx {down[3]:+.3f}"
    )
