import bpy
from mathutils import Vector

SCALE = 17.6
FBX = r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\unity6.6\Assets\Race_Track_Construction_Kit\FBX"


def cleanup_kind(kind):
    for ob in list(bpy.data.objects):
        if ob.name == kind or (ob.parent and ob.parent.name == kind):
            bpy.data.objects.remove(ob, do_unlink=True)


def ends(kind):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=FBX + "\\" + kind + ".fbx")
    created = [ob for ob in bpy.data.objects if ob not in before]
    empties = [ob for ob in created if ob.type == "EMPTY"]
    print("created", [(ob.name, ob.type) for ob in created])
    root = empties[0]
    pivot = root.matrix_world.translation.copy()
    road = next(ob for ob in created if ob.type == "MESH" and ob.name.startswith("Road"))
    curb = [ob for ob in created if ob.type == "MESH" and (ob.name.startswith("Curb") or ob.name.startswith("Carb"))]
    print("KIND", kind, "root", [round(v, 2) for v in pivot])
    corners = []
    for v in road.data.vertices:
        w = road.matrix_world @ v.co
        p = ((w.x - pivot.x) / SCALE, (w.y - pivot.y) / SCALE)
        corners.append(p)
        print("  road", [round(c, 3) for c in p])
    # curb centers
    for ob in curb:
        acc = Vector((0, 0, 0))
        for v in ob.data.vertices:
            acc += ob.matrix_world @ v.co
        acc /= len(ob.data.vertices)
        print("  curb", ob.name, [round((acc.x - pivot.x) / SCALE, 3), round((acc.y - pivot.y) / SCALE, 3)])
    for ob in created:
        bpy.data.objects.remove(ob, do_unlink=True)


for kind in ("Track_Straight", "Track_Curve_A", "Track_Curve_A_Flipped"):
    ends(kind)
