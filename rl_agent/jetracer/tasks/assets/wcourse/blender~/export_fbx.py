import os

import bpy

OUT = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse\wcourse-gym.fbx"

originals = [ob for ob in bpy.data.objects if ob.type == "MESH" and ob.name.startswith("Gen_")]
if not originals:
    raise RuntimeError("no generated meshes to export")

export_col = bpy.data.collections.new("FbxExport")
bpy.context.scene.collection.children.link(export_col)
copies = []
for ob in originals:
    copy = ob.copy()
    copy.data = ob.data.copy()
    export_col.objects.link(copy)
    copies.append(copy)

for ob in bpy.data.objects:
    ob.select_set(False)
for copy in copies:
    copy.select_set(True)
bpy.context.view_layer.objects.active = copies[0]

bpy.ops.export_scene.fbx(
    filepath=OUT,
    use_selection=True,
    path_mode="COPY",
    embed_textures=True,
    apply_scale_options="FBX_SCALE_ALL",
    bake_space_transform=True,
    object_types={"MESH"},
    bake_anim=False,
    mesh_smooth_type="FACE",
    axis_forward="-Z",
    axis_up="Y",
)

for copy in copies:
    mesh = copy.data
    bpy.data.objects.remove(copy, do_unlink=True)
    if mesh.users == 0:
        bpy.data.meshes.remove(mesh)
bpy.data.collections.remove(export_col)

print("exported", len(originals), "meshes", round(os.path.getsize(OUT) / (1024 * 1024), 1), "MB", OUT)
