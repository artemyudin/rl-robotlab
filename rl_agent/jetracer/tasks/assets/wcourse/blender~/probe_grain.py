import math

import bpy
from mathutils import Vector

road = bpy.data.objects["Gen_Road"]
me = road.data
uv = me.uv_layers.active.data
poly = me.polygons[100]
print("gen face")
for li in poly.loop_indices:
    vi = me.loops[li].vertex_index
    w = road.matrix_world @ me.vertices[vi].co
    print(" ", round(w.x, 3), round(w.y, 3), "uv", round(uv[li].uv.x, 3), round(uv[li].uv.y, 3))

def shot(name, center, distance, path):
    area = next(ar for ar in bpy.context.screen.areas if ar.type == "VIEW_3D")
    region = next(r for r in area.regions if r.type == "WINDOW")
    space = area.spaces.active
    space.shading.type = "MATERIAL"
    with bpy.context.temp_override(area=area, region=region):
        bpy.ops.view3d.view_axis(type="TOP")
    space.region_3d.view_perspective = "ORTHO"
    space.region_3d.view_location = center
    space.region_3d.view_distance = distance
    scene = bpy.context.scene
    scene.render.resolution_x = 700
    scene.render.resolution_y = 500
    scene.render.filepath = path
    with bpy.context.temp_override(area=area, region=region):
        bpy.ops.render.opengl(write_still=True, view_context=True)

kit = bpy.data.objects["Track_Straight_02"]
kit_center = sum((kit.matrix_world @ v.co for v in kit.data.vertices), Vector()) / len(kit.data.vertices)
shot("kit", kit_center, 1.4, r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse\blender~\grain-kit.png")

# A generated straight near the long wall: goals that share x.
goals = [ob for ob in bpy.data.objects if ob.name.startswith("Gen_Goal")]
groups = {}
for ob in goals:
    groups.setdefault(round(ob.location.x, 1), []).append(ob)
straight = max(groups.values(), key=len)
straight.sort(key=lambda ob: ob.location.y)
mid = straight[len(straight) // 2].location
shot("gen", Vector((mid.x, mid.y, 0.03)), 1.4, r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse\blender~\grain-gen.png")

for ob in bpy.data.objects:
    ob.select_set(ob.name.startswith("Track_") or ob.name.startswith("Gen_Road") or ob.name.startswith("Gen_Curb") or ob.name.startswith("Gen_Grass"))
area = next(ar for ar in bpy.context.screen.areas if ar.type == "VIEW_3D")
region = next(r for r in area.regions if r.type == "WINDOW")
space = area.spaces.active
with bpy.context.temp_override(area=area, region=region):
    bpy.ops.view3d.view_selected()
    bpy.ops.view3d.view_axis(type="TOP")
space.region_3d.view_perspective = "ORTHO"
for ob in bpy.data.objects:
    ob.select_set(False)
print("shots")
