import math

import bpy
from mathutils import Euler, Vector

ob = bpy.data.objects["Gen_Road"]
uv = ob.data.uv_layers.active.data
best = None
for poly in ob.data.polygons:
    for li in poly.loop_indices:
        u = uv[li].uv.x
        frac = abs(u - round(u))
        if best is None or frac < best[0]:
            vi = ob.data.loops[li].vertex_index
            w = ob.matrix_world @ ob.data.vertices[vi].co
            best = (frac, u, w)
print("nearest seam", "frac", round(best[0], 4), "u", round(best[1], 3), "at", round(best[2].x, 2), round(best[2].y, 2))

mid = best[2]
area = next(ar for ar in bpy.context.screen.areas if ar.type == "VIEW_3D")
region = next(r for r in area.regions if r.type == "WINDOW")
space = area.spaces.active
space.shading.type = "MATERIAL"
space.region_3d.view_perspective = "PERSP"
space.region_3d.view_location = (mid.x, mid.y, 0.04)
# Look along the road: use the face normal's horizontal perpendicular from the polygon.
poly = ob.data.polygons[0]
# Aim from the side, slightly above, same framing as the marked screenshot.
space.region_3d.view_rotation = Euler((math.radians(62), 0.0, math.radians(20)), "XYZ").to_quaternion()
space.region_3d.view_distance = 1.6
scene = bpy.context.scene
scene.render.resolution_x = 1000
scene.render.resolution_y = 750
scene.render.filepath = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse\blender~\wcourse-seam-close.png"
with bpy.context.temp_override(area=area, region=region):
    bpy.ops.render.opengl(write_still=True, view_context=True)

# Put the viewport back on both courses.
for item in bpy.data.objects:
    item.select_set(
        item.name.startswith("Track_")
        or item.name.startswith("Gen_Road")
        or item.name.startswith("Gen_Curb")
        or item.name.startswith("Gen_Grass")
    )
with bpy.context.temp_override(area=area, region=region):
    bpy.ops.view3d.view_selected()
    bpy.ops.view3d.view_axis(type="TOP")
space.region_3d.view_perspective = "ORTHO"
for item in bpy.data.objects:
    item.select_set(False)
print("restored")
