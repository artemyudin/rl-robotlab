"""Place the Unity race-track kit tiles so the W matches the editor view.

Each FBX is the tile Unity instances. Vertex positions are the Blender
import's world coordinates divided by 17.6 (Y-up centimetres, root scale
0.01, already laid flat). That frame is the offset from the prefab root,
which tiles_si.json places with Unity's yaw. A 180 degree turn puts the
long straight on the left, as in the Unity screenshot.
"""
import json
import math

import bpy

ROOT = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse"
FBX = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\unity6.6\Assets\Race_Track_Construction_Kit\FBX"
TEX = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\unity6.6\Assets\Race_Track_Construction_Kit\Textures"
OUT = ROOT + r"\blender~\wcourse-gym.blend"
SHOT = ROOT + r"\blender~\wcourse-gym-top.png"
SCALE = 17.6

tiles = json.loads(open(ROOT + r"\tiles_si.json", encoding="utf-8").read())["tiles"]
goals = json.loads(open(ROOT + r"\goals.json", encoding="utf-8").read())
shift = goals["origin_shift_m"]
centerline = json.loads(open(ROOT + r"\centerline.json", encoding="utf-8").read())["centerline_local_m"]

def keep_mesh(name):
    base = name.split(".")[0]
    return base.startswith(("Road", "Curb", "Carb", "Rail"))


def tex_mat(name, filename, rough=0.8):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tex = nt.nodes.new("ShaderNodeTexImage")
    img = bpy.data.images.load(TEX + "\\" + filename)
    img.colorspace_settings.name = "sRGB"
    tex.image = img
    tex.interpolation = "Smart"
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = rough
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.15
    return mat


mats = {
    "road": tex_mat("Kit_Asphalt", "Race_Track_Base_c.tif", 0.9),
    "curb": tex_mat("Kit_Curb", "Curb_01_c.tif", 0.55),
    "metal": tex_mat("Kit_Rail", "Metal_Barrier_2_c.tif", 0.4),
    "grass": tex_mat("Kit_Grass", "Grass_01_c.tif", 0.95),
}
white = bpy.data.materials.new("Kit_Line")
white.use_nodes = True
bsdf = next(n for n in white.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
bsdf.inputs["Base Color"].default_value = (0.95, 0.95, 0.93, 1)
bsdf.inputs["Roughness"].default_value = 0.45


def family(mat_name):
    n = (mat_name or "").lower()
    if "curb" in n:
        return "curb"
    if "grass" in n:
        return "grass"
    if "metal" in n or "barrier" in n:
        return "metal"
    if "snap" in n:
        return None
    return "road"


scene = bpy.context.scene
for ob in list(bpy.data.objects):
    bpy.data.objects.remove(ob, do_unlink=True)
for col in list(bpy.data.collections):
    bpy.data.collections.remove(col)

gym = bpy.data.collections.new("WCourseGym")
scene.collection.children.link(gym)


def bake(kind):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=FBX + "\\" + kind + ".fbx")
    created = [ob for ob in bpy.data.objects if ob not in before]
    me = bpy.data.meshes.new(kind)
    coords, faces, uvs, mat_of = [], [], [], []
    used = []
    for ob in created:
        if ob.type != "MESH":
            continue
        if not keep_mesh(ob.name):
            continue
        slot = ob.data.materials[0].name if ob.data.materials else ""
        fam = family(slot)
        if fam is None or fam == "grass":
            continue
        mat = mats[fam]
        if mat not in used:
            used.append(mat)
            me.materials.append(mat)
        mi = used.index(mat)
        base = len(coords)
        uv_layer = ob.data.uv_layers.active
        # The flipped curve's arc is authored 2.27 m off the prefab root.
        # Sliding it back onto the root puts those four tiles on the goals.
        shift_x = 2.2727 if kind == "Track_Curve_A_Flipped" else 0.0
        # Grow the bends a few percent about the arc center so the mouths
        # overlap the straights instead of leaving a strip of grass.
        if kind == "Track_Curve_A":
            cx, cy, grow = 2.2727, 0.0, 1.0
        elif kind == "Track_Curve_A_Flipped":
            cx, cy, grow = 0.0, 0.0, 1.0
        else:
            cx, cy, grow = 0.0, 0.0, 1.0
        for v in ob.data.vertices:
            w = ob.matrix_world @ v.co
            x = w.x / SCALE + shift_x
            y = w.y / SCALE
            coords.append((cx + (x - cx) * grow, cy + (y - cy) * grow, w.z / SCALE))
        for poly in ob.data.polygons:
            faces.append(tuple(base + i for i in poly.vertices))
            mat_of.append(mi)
            for li in poly.loop_indices:
                uvs.append(tuple(uv_layer.data[li].uv) if uv_layer else (0.0, 0.0))
    me.from_pydata(coords, [], faces)
    for poly, mi in zip(me.polygons, mat_of):
        poly.material_index = mi
    me.uv_layers.new(name="UVMap")
    for i, uv in enumerate(uvs):
        me.uv_layers.active.data[i].uv = uv
    if sum(p.normal.z for p in me.polygons) < 0:
        me.flip_normals()
    me.update()
    src = bpy.data.objects.new(kind + "_src", me)
    # Keep the template out of the gym; instances share the mesh.
    scene.collection.objects.link(src)
    src.hide_set(True)
    src.hide_render = True
    zs = [c[2] for c in coords]
    road_pts = [
        me.vertices[i].co
        for poly in me.polygons
        if "Asphalt" in me.materials[poly.material_index].name
        for i in poly.vertices
    ]
    rxs = [p.x for p in road_pts]
    rys = [p.y for p in road_pts]
    print(
        kind,
        "verts",
        len(coords),
        "road",
        len(road_pts),
        "x",
        round(min(rxs), 3),
        round(max(rxs), 3),
        "y",
        round(min(rys), 3),
        round(max(rys), 3),
        "z",
        round(min(zs), 3),
        round(max(zs), 3),
    )
    for ob in created:
        bpy.data.objects.remove(ob, do_unlink=True)
    return src


kinds = {k: bake(k) for k in ("Track_Straight", "Track_Curve_A", "Track_Curve_A_Flipped")}

for i, tile in enumerate(tiles):
    src = kinds[tile["kind"]]
    ob = src.copy()
    ob.name = f"{tile['kind']}_{i:02d}"
    gym.objects.link(ob)
    x, y = tile["pos"][0], tile["pos"][1]
    # Negated position turns the gym 180 deg so the long straight is on the
    # left. Yaw -unity (not +unity) is the rotation that lays each tile's
    # asphalt on the goal line in that frame.
    ob.location = (-x, -y, 0.0)
    ob.rotation_euler = (0.0, 0.0, -float(tile["yaw"]))
    # These pieces sit short of the next tile, so grass shows through the joint.
    # The chain 00-01-15-21 and curve 03 move up in Y onto the straights they
    # meet. Curve 06 also steps +X to meet the horizontal straight beside it.
    nudge = {
        # Chain along the lower-left bends: up onto straight 02 and straight 20.
        0: (0.0, 0.16),
        1: (0.0, 0.13),
        15: (0.0, 0.22),
        21: (0.04, 0.22),
        17: (-0.08, 0.0),
        # Straight 02, then the curve below it and the straights it also meets.
        2: (0.0, 0.03),
        3: (0.0, 0.16),
        4: (0.0, 0.16),
        5: (0.0, 0.16),
        # Curve 06 meets straight 05 (sideways) and straight 07 (above).
        6: (0.06, 0.16),
    }.get(i)
    if nudge:
        ob.location.x += nudge[0]
        ob.location.y += nudge[1]
    ob.hide_set(False)
    ob.hide_render = False

# Goal gates: cylinders across the asphalt. The flat quads spanned 0.80 m
# across the road and 0.07 m along it; the cylinder keeps both of those.
bpy.ops.mesh.primitive_cylinder_add(
    vertices=24,
    radius=0.035,
    depth=0.80,
    rotation=(math.pi / 2.0, 0.0, 0.0),
)
gate_src = bpy.context.active_object
bpy.ops.object.transform_apply(rotation=True)
gate_src.data.materials.append(white)


def tangent_at(lx, ly):
    """Tangent of the racing line at the sample nearest this gate."""
    best = min(
        range(len(centerline)),
        key=lambda i: (centerline[i][0] - lx) ** 2 + (centerline[i][1] - ly) ** 2,
    )
    # A short chord along the densified curve, not the stored Unity yaw.
    k = 6
    i0 = (best - k) % len(centerline)
    i1 = (best + k) % len(centerline)
    tx = centerline[i1][0] - centerline[i0][0]
    ty = centerline[i1][1] - centerline[i0][1]
    return math.atan2(ty, tx), centerline[best]


for g in goals["goals"]:
    tang, (lx, ly) = tangent_at(float(g["pos_local_m"][0]), float(g["pos_local_m"][1]))
    x = lx + float(shift[0])
    y = ly + float(shift[1])
    ob = gate_src.copy()
    ob.name = g["name"]
    gym.objects.link(ob)
    # Axis is local Y. tangent+pi (scene is turned 180 deg) lays that axis
    # across the road, perpendicular to the tangent at this point.
    ob.location = (-x, -y, 0.205)
    # Goal-17 and Goal-26 sit on the vertical straight, where the racing-line
    # chord is a few degrees off the curb. Square them to that wall.
    if g["name"] in ("Goal-17", "Goal-26"):
        ob.rotation_euler = (0.0, 0.0, math.pi / 2.0)
    else:
        ob.rotation_euler = (0.0, 0.0, tang + math.pi)
    ob.scale = (1.0, 1.0, 1.0)
bpy.data.objects.remove(gate_src, do_unlink=True)

# Grass field: 8x8 smaller blocks, each mapped with the kit texture once,
# so the ground is sharper than a couple of stretched tiles.
xs = [ob.location.x for ob in gym.objects]
ys = [ob.location.y for ob in gym.objects]
cx = 0.5 * (min(xs) + max(xs))
cy = 0.5 * (min(ys) + max(ys))
sx = (max(xs) - min(xs)) + 3.5
sy = (max(ys) - min(ys)) + 3.5
blocks = 8
dx = sx / blocks
dy = sy / blocks
bpy.ops.mesh.primitive_plane_add(size=1, location=(0.0, 0.0, 0.0))
grass_src = bpy.context.active_object
grass_src.data.materials.append(mats["grass"])
x0 = cx - sx / 2.0
y0 = cy - sy / 2.0
for ix in range(blocks):
    for iy in range(blocks):
        block = grass_src.copy()
        block.name = f"Grass_{ix:02d}_{iy:02d}"
        block.location = (x0 + (ix + 0.5) * dx, y0 + (iy + 0.5) * dy, 0.0)
        block.scale = (dx, dy, 1.0)
        gym.objects.link(block)
bpy.data.objects.remove(grass_src, do_unlink=True)

light_data = bpy.data.lights.new("Sun", "SUN")
light_data.energy = 4.5
light_data.angle = math.radians(8)
light = bpy.data.objects.new("Sun", light_data)
scene.collection.objects.link(light)
light.rotation_euler = (math.radians(50), math.radians(8), math.radians(20))

world = bpy.data.worlds.new("World")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes.get("Background")
if bg:
    bg.inputs[0].default_value = (0.55, 0.62, 0.58, 1)
    bg.inputs[1].default_value = 0.6

cam_data = bpy.data.cameras.new("Camera")
cam_data.lens = 35
cam = bpy.data.objects.new("Camera", cam_data)
scene.collection.objects.link(cam)
cam.location = (cx, cy - 14, 10)
scene.camera = cam

for ob in bpy.data.objects:
    ob.select_set(ob.name.startswith("Track_") and not ob.name.endswith("_src"))
area = next(a for a in bpy.context.screen.areas if a.type == "VIEW_3D")
region = next(r for r in area.regions if r.type == "WINDOW")
space = area.spaces.active
space.shading.type = "MATERIAL"
space.shading.use_scene_lights = True
space.clip_end = 500
with bpy.context.temp_override(area=area, region=region):
    bpy.ops.view3d.view_selected()
    bpy.ops.view3d.view_axis(type="TOP")
space.region_3d.view_perspective = "ORTHO"
for ob in bpy.data.objects:
    ob.select_set(False)

scene.render.resolution_x = 1200
scene.render.resolution_y = 1700
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = SHOT
with bpy.context.temp_override(area=area, region=region):
    bpy.ops.render.opengl(write_still=True, view_context=True)

bpy.ops.wm.save_as_mainfile(filepath=OUT)
print("saved", OUT, "tiles", len(tiles), "shot", SHOT)
