import bpy

path = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\unity6.6\Assets\Race_Track_Construction_Kit\FBX\Track_Straight.fbx"
before = set(bpy.data.objects)
bpy.ops.import_scene.fbx(filepath=path)
for ob in bpy.data.objects:
    if ob not in before or ob.type != "MESH":
        continue
    if ob not in before:
        pass
created = [ob for ob in bpy.data.objects if ob not in before and ob.type == "MESH"]
for ob in created:
    me = ob.data
    uv = len(me.uv_layers)
    mats = [s.name if s else "-" for s in me.materials]
    zs = [v.co.z for v in me.vertices] or [0]
    print(f"{ob.name:22} uv={uv} mats={mats} z={min(zs):.3f}..{max(zs):.3f} verts={len(me.vertices)}")
