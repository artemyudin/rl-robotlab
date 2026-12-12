import bpy

spots = {
    "joint_02_03": (3.45, -4.30),
    "joint_01_02": (3.46, -3.25),
    "joint_15_21": (1.78, 1.90),
    "joint_03_04": (1.90, -6.10),
    "joint_06_07": (-2.10, -4.42),
    "joint_21_20": (3.48, 3.62),
    "joint_06_05": (-0.35, -6.10),
}
scene = bpy.context.scene
area = next(a for a in bpy.context.screen.areas if a.type == "VIEW_3D")
region = next(r for r in area.regions if r.type == "WINDOW")
space = area.spaces.active
space.region_3d.view_perspective = "ORTHO"
space.region_3d.view_rotation = (1, 0, 0, 0)  # may not be top; set via view_axis
scene.render.resolution_x = 700
scene.render.resolution_y = 700
scene.render.image_settings.file_format = "PNG"
out_dir = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse\blender~"
with bpy.context.temp_override(area=area, region=region):
    bpy.ops.view3d.view_axis(type="TOP")
for name, (x, y) in spots.items():
    space.region_3d.view_location = (x, y, 0.0)
    space.region_3d.view_distance = 1.6
    path = out_dir + "\\" + name + ".png"
    scene.render.filepath = path
    with bpy.context.temp_override(area=area, region=region):
        bpy.ops.render.opengl(write_still=True, view_context=True)
    print("wrote", name)
