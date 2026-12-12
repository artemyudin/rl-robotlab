import json
import bpy

out = {}
for ob in bpy.data.objects:
    if not ob.name.endswith("_src"):
        continue
    pts = []
    seen = set()
    for poly in ob.data.polygons:
        if "Asphalt" not in ob.data.materials[poly.material_index].name:
            continue
        for vi in poly.vertices:
            c = ob.data.vertices[vi].co
            key = (round(c.x, 4), round(c.y, 4))
            if key in seen:
                continue
            seen.add(key)
            pts.append([key[0], key[1]])
    out[ob.name.replace("_src", "")] = pts
    print(ob.name, len(pts))

path = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse\blender~\road_pts.json"
open(path, "w", encoding="utf-8").write(json.dumps(out))
print("wrote", path)
