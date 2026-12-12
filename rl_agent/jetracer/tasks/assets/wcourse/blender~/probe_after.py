import math
import bpy

roads = {}
for ob in bpy.data.objects:
    if not ob.name.startswith("Track_") or ob.name.endswith("_src"):
        continue
    asphalt = [i for i, m in enumerate(ob.data.materials) if m and "Asphalt" in m.name]
    pts = []
    for poly in ob.data.polygons:
        if poly.material_index not in asphalt:
            continue
        for vi in poly.vertices:
            w = ob.matrix_world @ ob.data.vertices[vi].co
            pts.append((w.x, w.y))
    roads[ob.name] = pts

names = list(roads)
print("GAPS over 3cm")
for i, a in enumerate(names):
    for b in names[i + 1 :]:
        best = None
        for x, y in roads[a]:
            for ox, oy in roads[b]:
                d = math.hypot(x - ox, y - oy)
                if best is None or d < best[0]:
                    best = (d, ox - x, oy - y)
        if best[0] > 0.03 and best[0] < 1.5:
            print(f"  {a:28} {b:28} {best[0]:.3f}m dx {best[1]:+.3f} dy {best[2]:+.3f}")
