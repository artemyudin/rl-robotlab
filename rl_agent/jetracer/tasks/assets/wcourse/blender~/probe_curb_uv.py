import bpy

ob = bpy.data.objects["Track_Straight_02"]
me = ob.data
uv = me.uv_layers.active
mi = next(i for i, m in enumerate(me.materials) if "curb" in m.name.lower())
seen = set()
print("across edges")
for poly in me.polygons:
    if poly.material_index != mi:
        continue
    loops = list(poly.loop_indices)
    for a, b in zip(loops, loops[1:] + loops[:1]):
        key = tuple(sorted((me.loops[a].vertex_index, me.loops[b].vertex_index)))
        if key in seen:
            continue
        seen.add(key)
        du = abs(uv.data[a].uv.x - uv.data[b].uv.x)
        dv = abs(uv.data[a].uv.y - uv.data[b].uv.y)
        if dv < 0.05:
            continue
        wa = ob.matrix_world @ me.vertices[me.loops[a].vertex_index].co
        wb = ob.matrix_world @ me.vertices[me.loops[b].vertex_index].co
        dist = (wa - wb).length
        print(
            "len", round(dist, 3),
            "dv", round(dv, 3),
            "m/v", round(dist / dv, 3),
            "v", round(uv.data[a].uv.y, 3), round(uv.data[b].uv.y, 3),
            "z", round(wa.z, 3), round(wb.z, 3),
        )
