import math
import bpy

goals = [ob for ob in bpy.data.objects if ob.name.startswith("Goal-")]
roads = []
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
    roads.append(pts)

worst = (0.0, "")
inside = 0
for g in goals:
    d = min(math.hypot(g.location.x - x, g.location.y - y) for pts in roads for x, y in pts)
    # Vertices are the road edges, so the centerline is about 0.4 m inward.
    # A gate on the asphalt is within ~0.45 m of some edge vertex.
    if d < 0.5:
        inside += 1
    if d > worst[0]:
        worst = (d, g.name)
print(f"goals within 0.5m of road edge {inside}/{len(goals)}  worst {worst[1]} {worst[0]:.2f}m")
