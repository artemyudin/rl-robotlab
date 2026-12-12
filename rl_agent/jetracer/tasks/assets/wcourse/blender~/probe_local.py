import bpy

path = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\unity6.6\Assets\Race_Track_Construction_Kit\FBX\Track_Straight.fbx"
before = set(bpy.data.objects)
bpy.ops.import_scene.fbx(filepath=path)
created = [ob for ob in bpy.data.objects if ob not in before]
for ob in created:
    if ob.type != "MESH":
        loc = [round(v, 3) for v in ob.location]
        print("EMPTY", ob.name, "loc", loc, "scale", [round(v, 4) for v in ob.scale])
        continue
    if not (ob.name.startswith("Road") or ob.name.startswith("Carb") or ob.name.startswith("Curb")):
        continue
    print(ob.name, "parent", ob.parent.name if ob.parent else None)
    print("  loc", [round(v, 3) for v in ob.location])
    print("  rot", [round(v, 3) for v in ob.rotation_euler])
    print("  scale", [round(v, 4) for v in ob.scale])
    for v in ob.data.vertices:
        print("  v", [round(c, 3) for c in v.co])
