import bpy

ob = bpy.data.objects["Goal-1"]
xs = [v.co.x for v in ob.data.vertices]
ys = [v.co.y for v in ob.data.vertices]
zs = [v.co.z for v in ob.data.vertices]
print(
    ob.name,
    "verts",
    len(ob.data.vertices),
    "x",
    round(max(xs) - min(xs), 4),
    "y",
    round(max(ys) - min(ys), 4),
    "z",
    round(max(zs) - min(zs), 4),
    "locz",
    round(ob.location.z, 3),
)
