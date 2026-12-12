import bpy

ob = bpy.data.objects["Track_Straight_02"]
me = ob.data
uv = me.uv_layers.active
mi = next(i for i, m in enumerate(me.materials) if "asphalt" in m.name.lower() or "road" in m.name.lower())
print("slot", me.materials[mi].name)
seen = set()
rows = []
for poly in me.polygons:
    if poly.material_index != mi:
        continue
    loops = list(poly.loop_indices)
    for a, b in zip(loops, loops[1:] + loops[:1]):
        key = tuple(sorted((me.loops[a].vertex_index, me.loops[b].vertex_index)))
        if key in seen:
            continue
        seen.add(key)
        wa = ob.matrix_world @ me.vertices[me.loops[a].vertex_index].co
        wb = ob.matrix_world @ me.vertices[me.loops[b].vertex_index].co
        d = wb - wa
        du = uv.data[b].uv.x - uv.data[a].uv.x
        dv = uv.data[b].uv.y - uv.data[a].uv.y
        rows.append((d.length, d.x, d.y, du, dv, uv.data[a].uv.x, uv.data[a].uv.y, uv.data[b].uv.x, uv.data[b].uv.y))
rows.sort(key=lambda r: r[0], reverse=True)
for dist, dx, dy, du, dv, u0, v0, u1, v1 in rows[:12]:
    print(
        "len", round(dist, 3),
        "dxy", round(dx, 3), round(dy, 3),
        "du", round(du, 3), "dv", round(dv, 3),
        "uv", round(u0, 3), round(v0, 3), "->", round(u1, 3), round(v1, 3),
    )
