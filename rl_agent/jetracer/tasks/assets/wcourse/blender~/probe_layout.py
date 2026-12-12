import bpy

names = sorted(ob.name for ob in bpy.data.objects)
print("objects", len(names))
print("\n".join(names[:40]))
for name in names:
    if name.endswith("_src"):
        ob = bpy.data.objects[name]
        print(name, "mats", [m.name for m in ob.data.materials], "polys", len(ob.data.polygons))
