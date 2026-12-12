"""Build the continuous W, centered on the origin.

The path is a closed curve through the goal gates, so the bends are smooth
instead of the straight cuts between gates. Asphalt and curbs use the kit
textures. The ground is the same 8x8 grass blocks as the kit field.
"""
import json
import math

import bpy

ROOT = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse"
TEX = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\unity6.6\Assets\Race_Track_Construction_Kit\Textures"
OUT = ROOT + r"\blender~\wcourse-gym.blend"
SHOT = ROOT + r"\blender~\wcourse-compare-top.png"
CLOSE = ROOT + r"\blender~\wcourse-curve-close.png"

goals = json.loads(open(ROOT + r"\goals.json", encoding="utf-8").read())
shift = goals["origin_shift_m"]

ROAD_HALF = 0.40
CURB_W = 0.12
CURB_H = 0.07
ROAD_Z = 0.03
# Kit straight: the curb texture runs 8 times along the 1.136 m tile.
CURB_REPEAT = 1.136 / 8.0


def scene_xy(lx, ly):
    """Goal local metres to the framed gym (180 deg turn)."""
    return (-(lx + shift[0]), -(ly + shift[1]))


def centripetal(p0, p1, p2, p3, t, alpha=0.5):
    """Point at t in 0..1 on the p1-p2 span. Collinear points stay collinear."""
    def knot(ti, a, b):
        return ti + math.hypot(b[0] - a[0], b[1] - a[1]) ** alpha

    t0 = 0.0
    t1 = knot(t0, p0, p1)
    t2 = knot(t1, p1, p2)
    t3 = knot(t2, p2, p3)
    if t2 - t1 < 1e-8:
        return p1
    tt = t1 + (t2 - t1) * t

    def lerp(a, b, ta, tb):
        den = tb - ta
        if abs(den) < 1e-8:
            return a
        w = (tt - ta) / den
        return (a[0] + (b[0] - a[0]) * w, a[1] + (b[1] - a[1]) * w)

    a1 = lerp(p0, p1, t0, t1)
    a2 = lerp(p1, p2, t1, t2)
    a3 = lerp(p2, p3, t2, t3)
    b1 = lerp(a1, a2, t0, t2)
    b2 = lerp(a2, a3, t1, t3)
    return lerp(b1, b2, t1, t2)


ordered = sorted(goals["goals"], key=lambda g: int(g["index"]))
controls = [scene_xy(float(g["pos_local_m"][0]), float(g["pos_local_m"][1])) for g in ordered]
count = len(controls)
pts = []
for i in range(count):
    p0 = controls[(i - 1) % count]
    p1 = controls[i]
    p2 = controls[(i + 1) % count]
    p3 = controls[(i + 2) % count]
    chord = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
    steps = max(8, int(math.ceil(chord / 0.02)))
    for s in range(steps):
        pts.append(centripetal(p0, p1, p2, p3, s / steps))
n = len(pts)

normals = []
for i in range(n):
    x0, y0 = pts[(i - 1) % n]
    x1, y1 = pts[(i + 1) % n]
    tx, ty = x1 - x0, y1 - y0
    length = math.hypot(tx, ty) or 1.0
    normals.append((-ty / length, tx / length))

dist = [0.0]
for i in range(1, n):
    dist.append(dist[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
loop_len = dist[-1] + math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1])

offset_x = -0.5 * (min(p[0] for p in pts) + max(p[0] for p in pts))
offset_y = -0.5 * (min(p[1] for p in pts) + max(p[1] for p in pts))


def place(x, y):
    return (x + offset_x, y + offset_y)


for ob in list(bpy.data.objects):
    if ob.name.startswith(("Gen_", "Track_", "Grass_", "Goal-")):
        bpy.data.objects.remove(ob, do_unlink=True)
gym = bpy.data.collections.get("WCourseGym")
if gym is not None:
    bpy.data.collections.remove(gym)
for name in ("Gen_Grass", "Gen_Blade", "Gen_Asphalt"):
    mat = bpy.data.materials.get(name)
    if mat is not None:
        bpy.data.materials.remove(mat)
old_crop = bpy.data.images.get("Gen_Asphalt_Crop")
if old_crop is not None:
    bpy.data.images.remove(old_crop)
blades = bpy.data.node_groups.get("Gen_GrassBlades")
if blades is not None:
    bpy.data.node_groups.remove(blades)

col = bpy.data.collections.get("WCourseGenerated")
if col is None:
    col = bpy.data.collections.new("WCourseGenerated")
    bpy.context.scene.collection.children.link(col)


def crop_sides(filename, inset):
    """Drop the white painted strips on the left and right of the asphalt tile."""
    src = bpy.data.images.load(TEX + "\\" + filename)
    w, h = src.size
    nw = w - 2 * inset
    src_px = [0.0] * (w * h * 4)
    src.pixels.foreach_get(src_px)
    out = [0.0] * (nw * h * 4)
    row = w * 4
    keep = nw * 4
    skip = inset * 4
    for y in range(h):
        base = y * row + skip
        out[y * keep:(y + 1) * keep] = src_px[base:base + keep]
    img = bpy.data.images.new("Gen_Asphalt_Crop", nw, h, alpha=True)
    img.pixels.foreach_set(out)
    img.pack()
    img.colorspace_settings.name = "sRGB"
    bpy.data.images.remove(src)
    return img


def tex_mat(name, filename, rough, image=None):
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = next(node for node in nt.nodes if node.type == "BSDF_PRINCIPLED")
        tex = nt.nodes.new("ShaderNodeTexImage")
        if image is None:
            image = bpy.data.images.load(TEX + "\\" + filename)
            image.colorspace_settings.name = "sRGB"
        tex.image = image
        tex.extension = "REPEAT"
        tex.interpolation = "Smart"
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = rough
    return mat


asphalt = tex_mat("Gen_Asphalt", "Race_Track_Base_c.tif", 0.9, crop_sides("Race_Track_Base_c.tif", 80))
curb_mat = tex_mat("Gen_Curb", "Curb_01_c.tif", 0.55)
grass_mat = tex_mat("Gen_Grass", "Grass_01_c.tif", 0.95)
white = bpy.data.materials.get("Gen_Line")
if white is None:
    white = bpy.data.materials.new("Gen_Line")
    white.use_nodes = True
    bsdf = next(node for node in white.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (0.95, 0.95, 0.93, 1)
    bsdf.inputs["Roughness"].default_value = 0.45


def ribbon(profile, along_repeat, along_axis="U"):
    """profile is (offset along the left normal, z, across-uv) at each station.

    along_axis is which texture axis follows the road. The kit asphalt uses V
    along the road and U across it, so the grain runs with the track.
    """
    kcount = len(profile)
    verts = []
    for i in range(n):
        nx, ny = normals[i]
        x, y = place(*pts[i])
        for offset, z, _across in profile:
            verts.append((x + nx * offset, y + ny * offset, z))
    faces = []
    face_uvs = []
    for i in range(n):
        j = (i + 1) % n
        v0 = dist[i] / along_repeat
        v1 = (dist[j] if j != 0 else loop_len) / along_repeat
        for k in range(kcount - 1):
            faces.append((i * kcount + k, j * kcount + k, j * kcount + k + 1, i * kcount + k + 1))
            across0 = profile[k][2]
            across1 = profile[k + 1][2]
            if along_axis == "V":
                quad = [(across0, v0), (across0, v1), (across1, v1), (across1, v0)]
            else:
                quad = [(v0, across0), (v1, across0), (v1, across1), (v0, across1)]
            face_uvs.append(quad)
    me = bpy.data.meshes.new("GenRibbon")
    me.from_pydata(verts, [], faces)
    me.uv_layers.new(name="UVMap")
    for poly, uv in zip(me.polygons, face_uvs):
        for k, loop_index in enumerate(poly.loop_indices):
            me.uv_layers.active.data[loop_index].uv = uv[k]
    if sum(p.normal.z for p in me.polygons) < 0:
        me.flip_normals()
    for poly in me.polygons:
        poly.use_smooth = True
    me.update()
    return me


def add_obj(name, mesh, material):
    mesh.materials.append(material)
    ob = bpy.data.objects.new(name, mesh)
    col.objects.link(ob)
    return ob


# Asphalt, then a raised curb on each side. The inner lip tucks under the
# road so the grass cannot show at the seam. The texture's red and white
# run along the curb; its asphalt edge stays against the road.
# Kit straight maps one texture length along the 1.136 m tile, across the road.
add_obj("Gen_Road", ribbon([
    (ROAD_HALF, ROAD_Z, 0.0),
    (-ROAD_HALF, ROAD_Z, 1.0),
], 1.136, along_axis="V"), asphalt)
curb_profile_l = [
    (ROAD_HALF - 0.02, ROAD_Z - 0.004, 0.0),
    (ROAD_HALF, ROAD_Z, 0.08),
    (ROAD_HALF + CURB_W, ROAD_Z + CURB_H, 0.85),
    (ROAD_HALF + CURB_W + 0.01, 0.0, 1.0),
]
curb_profile_r = [(-offset, z, across) for offset, z, across in curb_profile_l]
add_obj("Gen_Curb_L", ribbon(curb_profile_l, CURB_REPEAT), curb_mat)
add_obj("Gen_Curb_R", ribbon(curb_profile_r, CURB_REPEAT), curb_mat)

bpy.ops.mesh.primitive_cylinder_add(
    vertices=24,
    radius=0.035,
    depth=0.80,
    rotation=(math.pi / 2.0, 0.0, 0.0),
)
gate_src = bpy.context.active_object
bpy.ops.object.transform_apply(rotation=True)
gate_src.data.materials.append(white)


def nearest_tangent(lx, ly):
    sx, sy = scene_xy(lx, ly)
    best = min(range(n), key=lambda i: (pts[i][0] - sx) ** 2 + (pts[i][1] - sy) ** 2)
    x0, y0 = pts[(best - 4) % n]
    x1, y1 = pts[(best + 4) % n]
    return math.atan2(y1 - y0, x1 - x0), pts[best]


for g in ordered:
    tang, (sx, sy) = nearest_tangent(float(g["pos_local_m"][0]), float(g["pos_local_m"][1]))
    x, y = place(sx, sy)
    ob = gate_src.copy()
    ob.name = "Gen_" + g["name"]
    col.objects.link(ob)
    ob.location = (x, y, ROAD_Z + 0.035)
    ob.rotation_euler = (0.0, 0.0, tang)
bpy.data.objects.remove(gate_src, do_unlink=True)

placed = [place(*p) for p in pts]
pad = 3.0
min_x = min(p[0] for p in placed) - CURB_W
max_x = max(p[0] for p in placed) + CURB_W
min_y = min(p[1] for p in placed) - CURB_W
max_y = max(p[1] for p in placed) + CURB_W
cx = 0.5 * (min_x + max_x)
cy = 0.5 * (min_y + max_y)
sx = (max_x - min_x) + pad * 2
sy = (max_y - min_y) + pad * 2
blocks = 8
dx = sx / blocks
dy = sy / blocks
bpy.ops.mesh.primitive_plane_add(size=1, location=(0.0, 0.0, 0.0))
grass_src = bpy.context.active_object
grass_src.data.materials.append(grass_mat)
x0 = cx - sx / 2.0
y0 = cy - sy / 2.0
for ix in range(blocks):
    for iy in range(blocks):
        block = grass_src.copy()
        block.name = f"Gen_Grass_{ix:02d}_{iy:02d}"
        block.location = (x0 + (ix + 0.5) * dx, y0 + (iy + 0.5) * dy, 0.0)
        block.scale = (dx, dy, 1.0)
        col.objects.link(block)
bpy.data.objects.remove(grass_src, do_unlink=True)

# Sharpest bend, for the close-up.
sharp_i = 0
sharp_turn = 0.0
for i in range(n):
    ax, ay = pts[(i - 8) % n]
    bx, by = pts[i]
    cx_, cy_ = pts[(i + 8) % n]
    v1 = (bx - ax, by - ay)
    v2 = (cx_ - bx, cy_ - by)
    turn = abs(math.atan2(v1[0] * v2[1] - v1[1] * v2[0], v1[0] * v2[0] + v1[1] * v2[1]))
    if turn > sharp_turn:
        sharp_turn = turn
        sharp_i = i
bend = place(*pts[sharp_i])

for ob in bpy.data.objects:
    ob.select_set(False)
area = next(a for a in bpy.context.screen.areas if a.type == "VIEW_3D")
region = next(r for r in area.regions if r.type == "WINDOW")
space = area.spaces.active
space.shading.type = "MATERIAL"
scene = bpy.context.scene
scene.render.image_settings.file_format = "PNG"

with bpy.context.temp_override(area=area, region=region):
    bpy.ops.view3d.view_axis(type="TOP")
space.region_3d.view_perspective = "ORTHO"
space.region_3d.view_location = (bend[0], bend[1], 0.0)
space.region_3d.view_distance = 4.0
scene.render.resolution_x = 900
scene.render.resolution_y = 900
scene.render.filepath = CLOSE
with bpy.context.temp_override(area=area, region=region):
    bpy.ops.render.opengl(write_still=True, view_context=True)

for ob in bpy.data.objects:
    ob.select_set(
        ob.name.startswith("Gen_Road")
        or ob.name.startswith("Gen_Curb")
        or ob.name.startswith("Gen_Grass")
    )
with bpy.context.temp_override(area=area, region=region):
    bpy.ops.view3d.view_selected()
    bpy.ops.view3d.view_axis(type="TOP")
space.region_3d.view_perspective = "ORTHO"
for ob in bpy.data.objects:
    ob.select_set(False)
scene.render.resolution_x = 1600
scene.render.resolution_y = 1100
scene.render.filepath = SHOT
with bpy.context.temp_override(area=area, region=region):
    bpy.ops.render.opengl(write_still=True, view_context=True)
bpy.ops.wm.save_as_mainfile(filepath=OUT)
print("centered", round(offset_x, 2), round(offset_y, 2), "samples", n)
