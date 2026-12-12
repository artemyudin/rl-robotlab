import bpy

FBX = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\unity6.6\Assets\Race_Track_Construction_Kit\FBX"
before = set(bpy.data.objects)
bpy.ops.import_scene.fbx(filepath=FBX + r"\Track_Straight.fbx")
created = [ob for ob in bpy.data.objects if ob not in before]
lines = []
for ob in created:
    mats = [m.name for m in ob.data.materials] if ob.type == "MESH" else []
    n = len(ob.data.vertices) if ob.type == "MESH" else 0
    lines.append(f"{ob.type:6} {ob.name:40} parent={getattr(ob.parent, 'name', None)} verts={n} mats={mats}")
print("\n".join(lines))
for ob in created:
    bpy.data.objects.remove(ob, do_unlink=True)
