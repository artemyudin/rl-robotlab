import bpy

ob = next(o for o in bpy.data.objects if o.name.startswith("Track_Straight"))
zs = {}
for v in ob.data.vertices:
    w = ob.matrix_world @ v.co
    key = round(w.z, 3)
    zs[key] = zs.get(key, 0) + 1
print("object", ob.name, "verts", len(ob.data.vertices))
print("z counts", sorted(zs.items()))
xs = [(ob.matrix_world @ v.co).x for v in ob.data.vertices]
ys = [(ob.matrix_world @ v.co).y for v in ob.data.vertices]
zs2 = [(ob.matrix_world @ v.co).z for v in ob.data.vertices]
print("span", round(min(xs), 3), round(max(xs), 3), round(min(ys), 3), round(max(ys), 3), round(min(zs2), 3), round(max(zs2), 3))
