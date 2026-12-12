"""Bake a MuJoCo OBJ road ribbon from the goal-ordered centerline.

Produces ``road_ribbon.obj`` (SI meters, Z-up) so the W-course looks like a
continuous asphalt strip instead of misplaced kit tiles.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
HALF_W = 0.40  # asphalt half-width (m); curbs sit outside this


def main() -> None:
    doc = json.loads((HERE / "centerline.json").read_text(encoding="utf-8"))
    cl = np.asarray(doc["centerline_local_m"], dtype=np.float64)
    # Unit left normals for a closed loop.
    prev = np.roll(cl, 1, axis=0)
    nxt = np.roll(cl, -1, axis=0)
    tang = nxt - prev
    tang /= np.linalg.norm(tang, axis=1, keepdims=True).clip(min=1e-8)
    left = np.stack([-tang[:, 1], tang[:, 0]], axis=1)

    inner = cl + HALF_W * left
    outer = cl - HALF_W * left
    n = len(cl)
    # Two rings of verts: inner then outer; Z≈1 mm so road sits on the floor box.
    z = 0.001
    verts = []
    for p in inner:
        verts.append((float(p[0]), float(p[1]), z))
    for p in outer:
        verts.append((float(p[0]), float(p[1]), z))

    faces = []
    for i in range(n):
        i0 = i
        i1 = (i + 1) % n
        o0 = n + i
        o1 = n + ((i + 1) % n)
        # two triangles per quad (inner-outer strip)
        faces.append((i0 + 1, o0 + 1, o1 + 1))
        faces.append((i0 + 1, o1 + 1, i1 + 1))

    lines = ["# W-course road ribbon from Goal-1..N centerline"]
    for x, y, zz in verts:
        lines.append(f"v {x:.6f} {y:.6f} {zz:.6f}")
    for a, b, c in faces:
        lines.append(f"f {a} {b} {c}")
    out = HERE / "road_ribbon.obj"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out}  verts={len(verts)} faces={len(faces)} half_w={HALF_W}")


if __name__ == "__main__":
    main()
