"""Closed-loop racetrack sub-terrain generator for JetRacer in mjlab.

Generates stadium / rounded-rectangle walled tracks at 1:1 SI scale inside
``mjlab.terrains.TerrainGeneratorCfg`` sub-terrain patches, with optional
interior chicanes controlled by ``difficulty`` in [0, 1].
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import itertools
import json
import math
from pathlib import Path

import mujoco
import numpy as np

from mjlab.terrains.terrain_generator import SubTerrainCfg, TerrainGeometry, TerrainOutput
from mjlab.terrains.utils import make_plane

_ROAD_RGBA = (0.18, 0.18, 0.20, 1.0)
_FBX_CURB_RGBA = (0.85, 0.85, 0.82, 1.0)
_WALL_RGBA = (0.72, 0.25, 0.22, 1.0)
_CURB_RED_RGBA = (0.78, 0.18, 0.16, 1.0)
_CURB_WHITE_RGBA = (0.92, 0.92, 0.90, 1.0)
_GRASS_RGBA = (0.28, 0.52, 0.24, 1.0)
_GOAL_RGBA = (0.98, 0.98, 0.96, 1.0)
_HOME_FLOOR_RGBA = (0.58, 0.48, 0.38, 1.0)
_FENCE_PANEL_RGBA = (0.64, 0.65, 0.67, 0.45)
_FENCE_POST_RGBA = (0.06, 0.06, 0.07, 1.0)
_WALL_SEQ = itertools.count()
_HOME_ASSETS_DIR = Path(__file__).resolve().parent / "assets" / "home_track"


@lru_cache(maxsize=2)
def _load_home_layout(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# Unity JetRacer W-course (hand-built w-course-jetracer Race Track Construction
# Kit tiles) uses sim units where the car box is ~4.3 long vs 0.243 m real → K≈17.6.
# Do NOT use TrackGenerator 16×7 defaults — those make a plain oval, not the W.
UNITY_WCOURSE_SCALE = 17.6  # sim units per real meter
UNITY_WCOURSE_TILE_M = 20.0 / UNITY_WCOURSE_SCALE
# Drivable asphalt width ≈ 3–4 JetRacer widths (matches sac-lap.gif).
UNITY_WCOURSE_CORRIDOR_M = 0.80
# Visual road surface in gym_road.obj sits at z = 0.03 m (ROAD_Z in build_generated_track.py).
UNITY_WCOURSE_ROAD_Z_M = 0.03
# Invisible collision/lidar curb boxes (must exceed laser_link z ≈ 0.17 m;
# visual curb appearance comes from the textured FBX curb meshes).
UNITY_WCOURSE_WALL_H_M = 0.30
UNITY_WCOURSE_WALL_T_M = 0.025
_WCOURSE_ASSETS_DIR = Path(__file__).resolve().parent / "assets" / "wcourse"


@lru_cache(maxsize=4)
def _load_wcourse_centerline(path: str, mtime_ns: int) -> dict:
    del mtime_ns  # cache key only — bust when the JSON file changes on disk
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_rounded_rect_centerline(
    width: float,
    height: float,
    corner_radius: float,
    samples_per_straight: int = 24,
    samples_per_corner: int = 12,
) -> np.ndarray:
    """Closed CCW rounded-rectangle centerline ``(N, 2)`` centered at (0, 0).

    Matches Unity ``TrackGenerator`` rectangle + rounded corners (no chicanes):
    outer span ``width`` × ``height`` is the distance between opposite straight
    centerlines (Unity cell-center span after SI scale).
    """
    half_w = 0.5 * width
    half_h = 0.5 * height
    r = float(np.clip(corner_radius, 1e-3, min(half_w, half_h) - 1e-3))
    pts: list[np.ndarray] = []

    # Bottom straight: x -half_w+r → +half_w-r, y = -half_h
    xs = np.linspace(-half_w + r, half_w - r, samples_per_straight, endpoint=False)
    for x in xs:
        pts.append(np.array([x, -half_h], dtype=np.float64))

    # Bottom-right corner: center (+half_w-r, -half_h+r), -90° → 0°
    angs = np.linspace(-0.5 * math.pi, 0.0, samples_per_corner, endpoint=False)
    cx, cy = half_w - r, -half_h + r
    for a in angs:
        pts.append(np.array([cx + r * math.cos(a), cy + r * math.sin(a)], dtype=np.float64))

    # Right straight: y -half_h+r → +half_h-r, x = +half_w
    ys = np.linspace(-half_h + r, half_h - r, samples_per_straight, endpoint=False)
    for y in ys:
        pts.append(np.array([half_w, y], dtype=np.float64))

    # Top-right corner: center (+half_w-r, +half_h-r), 0° → +90°
    angs = np.linspace(0.0, 0.5 * math.pi, samples_per_corner, endpoint=False)
    cx, cy = half_w - r, half_h - r
    for a in angs:
        pts.append(np.array([cx + r * math.cos(a), cy + r * math.sin(a)], dtype=np.float64))

    # Top straight: x +half_w-r → -half_w+r, y = +half_h
    xs = np.linspace(half_w - r, -half_w + r, samples_per_straight, endpoint=False)
    for x in xs:
        pts.append(np.array([x, half_h], dtype=np.float64))

    # Top-left corner: center (-half_w+r, +half_h-r), +90° → +180°
    angs = np.linspace(0.5 * math.pi, math.pi, samples_per_corner, endpoint=False)
    cx, cy = -half_w + r, half_h - r
    for a in angs:
        pts.append(np.array([cx + r * math.cos(a), cy + r * math.sin(a)], dtype=np.float64))

    # Left straight: y +half_h-r → -half_h+r, x = -half_w
    ys = np.linspace(half_h - r, -half_h + r, samples_per_straight, endpoint=False)
    for y in ys:
        pts.append(np.array([-half_w, y], dtype=np.float64))

    # Bottom-left corner: center (-half_w+r, -half_h+r), +180° → +270°
    angs = np.linspace(math.pi, 1.5 * math.pi, samples_per_corner, endpoint=False)
    cx, cy = -half_w + r, -half_h + r
    for a in angs:
        pts.append(np.array([cx + r * math.cos(a), cy + r * math.sin(a)], dtype=np.float64))

    return np.stack(pts, axis=0)


def build_oval_centerline(
    half_straight: float,
    turn_radius: float,
    chicane_amp: float = 0.0,
    samples_per_segment: int = 24,
) -> np.ndarray:
    """Return a closed CCW centerline polyline ``(N, 2)`` centered at (0, 0).

    The bottom straight stays flat (``y = -turn_radius``) so the car spawns
    aligned with ``+X``; any chicane sits smoothly on the top straight.
    """
    pts: list[np.ndarray] = []

    # Bottom straight: x from -L to +L, y = -R (flat launch straight)
    xs = np.linspace(-half_straight, half_straight, samples_per_segment, endpoint=False)
    for x in xs:
        pts.append(np.array([x, -turn_radius], dtype=np.float64))

    # Right U-turn: center (+L, 0), angle -pi/2 -> +pi/2
    angs = np.linspace(-0.5 * math.pi, 0.5 * math.pi, samples_per_segment, endpoint=False)
    for a in angs:
        pts.append(np.array([half_straight + turn_radius * math.cos(a), turn_radius * math.sin(a)], dtype=np.float64))

    # Top straight: x from +L to -L, y = +R (with optional smooth S-chicane)
    xs_top = np.linspace(half_straight, -half_straight, samples_per_segment, endpoint=False)
    for x in xs_top:
        u = (half_straight - x) / max(2.0 * half_straight, 1e-6)
        dy = chicane_amp * math.sin(2.0 * math.pi * u) * (math.sin(math.pi * u) ** 2)
        pts.append(np.array([x, turn_radius + dy], dtype=np.float64))

    # Left U-turn: center (-L, 0), angle +pi/2 -> +3pi/2
    angs_left = np.linspace(0.5 * math.pi, 1.5 * math.pi, samples_per_segment, endpoint=False)
    for a in angs_left:
        pts.append(np.array([-half_straight + turn_radius * math.cos(a), turn_radius * math.sin(a)], dtype=np.float64))

    return np.stack(pts, axis=0)


def _offset_closed_polyline(centerline: np.ndarray, offset: float) -> np.ndarray:
    """Offset a closed CCW polyline by ``offset`` (+ = inward left normal, - = outward)."""
    prev_pts = np.roll(centerline, 1, axis=0)
    next_pts = np.roll(centerline, -1, axis=0)
    tang = next_pts - prev_pts
    tang_norm = np.linalg.norm(tang, axis=-1, keepdims=True).clip(min=1e-8)
    tang = tang / tang_norm
    normal = np.stack([-tang[:, 1], tang[:, 0]], axis=-1)
    return centerline + offset * normal


def centerline_tangents(centerline: np.ndarray) -> np.ndarray:
    prev_pts = np.roll(centerline, 1, axis=0)
    next_pts = np.roll(centerline, -1, axis=0)
    tang = next_pts - prev_pts
    return tang / np.linalg.norm(tang, axis=-1, keepdims=True).clip(min=1e-8)


def _add_wall_loop(
    body: mujoco.MjsBody,
    loop_pts: np.ndarray,
    wall_height: float,
    wall_thickness: float,
    rgba: tuple[float, float, float, float],
) -> list[TerrainGeometry]:
    geoms: list[TerrainGeometry] = []
    n = len(loop_pts)
    for i in range(n):
        p0 = loop_pts[i]
        p1 = loop_pts[(i + 1) % n]
        seg = p1 - p0
        length = float(np.linalg.norm(seg))
        if length < 1e-4:
            continue
        mid = 0.5 * (p0 + p1)
        yaw = math.atan2(float(seg[1]), float(seg[0]))
        half_yaw = 0.5 * yaw
        geom = body.add_geom(
            name=f"wall_{next(_WALL_SEQ)}",
            type=mujoco.mjtGeom.mjGEOM_BOX,
            size=(0.5 * length + 0.5 * wall_thickness, 0.5 * wall_thickness, 0.5 * wall_height),
            pos=(float(mid[0]), float(mid[1]), 0.5 * wall_height),
            quat=(math.cos(half_yaw), 0.0, 0.0, math.sin(half_yaw)),
        )
        geoms.append(TerrainGeometry(geom=geom, color=rgba))
    return geoms


@dataclass(kw_only=True)
class TrackLoopTerrainCfg(SubTerrainCfg):
    """Walled closed-loop track patch inside a TerrainGenerator grid."""

    corridor_width_range: tuple[float, float] = (1.20, 0.85)
    half_straight: float = 2.6
    turn_radius: float = 1.6
    max_chicane_amp: float = 0.55
    wall_height: float = 0.25
    wall_thickness: float = 0.08
    samples_per_segment: int = 20

    def centerline_local(self, difficulty: float) -> np.ndarray:
        center = np.array([0.5 * self.size[0], 0.5 * self.size[1]], dtype=np.float64)
        chicane = float(difficulty) * self.max_chicane_amp
        return build_oval_centerline(
            half_straight=self.half_straight,
            turn_radius=self.turn_radius,
            chicane_amp=chicane,
            samples_per_segment=self.samples_per_segment,
        ) + center

    def spawn_origin_local(self) -> np.ndarray:
        center = np.array([0.5 * self.size[0], 0.5 * self.size[1]], dtype=np.float64)
        # Middle of the flat bottom straight, heading +X
        return np.array([center[0] - 0.3 * self.half_straight, center[1] - self.turn_radius, 0.0], dtype=np.float64)

    def function(
        self, difficulty: float, spec: mujoco.MjSpec, rng: np.random.Generator
    ) -> TerrainOutput:
        del rng
        body = spec.body("terrain")
        geometries: list[TerrainGeometry] = []

        for box in make_plane(body, self.size, 0.0, center_zero=False):
            geometries.append(TerrainGeometry(geom=box, color=_ROAD_RGBA))

        corridor_w = self.corridor_width_range[0] + float(difficulty) * (
            self.corridor_width_range[1] - self.corridor_width_range[0]
        )
        half_w = 0.5 * corridor_w

        centerline = self.centerline_local(difficulty)
        inner_wall = _offset_closed_polyline(centerline, +half_w)
        outer_wall = _offset_closed_polyline(centerline, -half_w)

        geometries.extend(_add_wall_loop(body, inner_wall, self.wall_height, self.wall_thickness, _WALL_RGBA))
        geometries.extend(_add_wall_loop(body, outer_wall, self.wall_height, self.wall_thickness, _WALL_RGBA))

        return TerrainOutput(origin=self.spawn_origin_local(), geometries=geometries)


@dataclass(kw_only=True)
class HomeTrackTerrainCfg(SubTerrainCfg):
    """Real2Sim fence-wrapped home track (layout-v2.json + mat.png) at 1:1 SI scale."""

    layout_path: str = str(_HOME_ASSETS_DIR / "layout-v2.json")
    mat_texture_path: str = str(_HOME_ASSETS_DIR / "mat.png")
    mat_mesh_path: str = str(_HOME_ASSETS_DIR / "mat_quad.obj")
    mat_offset: tuple[float, float] = (0.75, 0.75)
    # Inset inner fence ring inside the island yellow corner curves so the
    # curved yellow borders remain clearly visible outside the interior fences.
    inner_barrier_bounds: tuple[float, float, float, float] = (0.63, 0.63, 2.57, 2.17)
    inner_edge_margin: float = 0.15
    corridor_width_range: tuple[float, float] = (0.58, 0.58)
    wall_thickness: float = 0.015

    def _layout(self) -> dict:
        return _load_home_layout(self.layout_path)

    def _partition_panels(self) -> tuple[list[dict], list[dict], tuple[float, float, float, float]]:
        layout = self._layout()
        w = float(layout["mat"]["width"])
        l = float(layout["mat"]["length"])
        m = self.inner_edge_margin

        def is_inside(x: float, y: float) -> bool:
            return m < x < (w - m) and m < y < (l - m)

        inner_raw: list[dict] = []
        outer: list[dict] = []
        for p in layout.get("fence_panels", []):
            x1, y1, x2, y2 = float(p["x1"]), float(p["y1"]), float(p["x2"]), float(p["y2"])
            if is_inside(x1, y1) and is_inside(x2, y2):
                inner_raw.append(dict(p))
            else:
                outer.append(dict(p))

        if not inner_raw:
            return outer, [], (0.025, 0.05, 3.175, 2.75)

        ib_x0 = min(min(float(p["x1"]), float(p["x2"])) for p in inner_raw)
        ib_x1 = max(max(float(p["x1"]), float(p["x2"])) for p in inner_raw)
        ib_y0 = min(min(float(p["y1"]), float(p["y2"])) for p in inner_raw)
        ib_y1 = max(max(float(p["y1"]), float(p["y2"])) for p in inner_raw)
        tx0, ty0, tx1, ty1 = self.inner_barrier_bounds
        inner_mapped: list[dict] = []
        for p in inner_raw:
            q = dict(p)
            q["x1"] = tx0 + (float(p["x1"]) - ib_x0) * (tx1 - tx0) / max(ib_x1 - ib_x0, 1e-6)
            q["x2"] = tx0 + (float(p["x2"]) - ib_x0) * (tx1 - tx0) / max(ib_x1 - ib_x0, 1e-6)
            q["y1"] = ty0 + (float(p["y1"]) - ib_y0) * (ty1 - ty0) / max(ib_y1 - ib_y0, 1e-6)
            q["y2"] = ty0 + (float(p["y2"]) - ib_y0) * (ty1 - ty0) / max(ib_y1 - ib_y0, 1e-6)
            inner_mapped.append(q)

        ob_x0 = min(min(float(p["x1"]), float(p["x2"])) for p in outer)
        ob_x1 = max(max(float(p["x1"]), float(p["x2"])) for p in outer)
        ob_y0 = min(min(float(p["y1"]), float(p["y2"])) for p in outer)
        ob_y1 = max(max(float(p["y1"]), float(p["y2"])) for p in outer)
        return outer, inner_mapped, (ob_x0, ob_y0, ob_x1, ob_y1)

    def centerline_local(self, difficulty: float = 0.0) -> np.ndarray:
        del difficulty
        _, _, (ob_x0, ob_y0, ob_x1, ob_y1) = self._partition_panels()
        ib_x0, ib_y0, ib_x1, ib_y1 = self.inner_barrier_bounds
        x_l = 0.5 * (ob_x0 + ib_x0)
        x_r = 0.5 * (ob_x1 + ib_x1)
        y_b = 0.5 * (ob_y0 + ib_y0)
        y_t = 0.5 * (ob_y1 + ib_y1)

        # Clockwise loop (matching layout-v2.json): left straight +Y -> top +X -> right -Y -> bottom -X
        arc_segs = 10
        raw_pts: list[np.ndarray] = []

        def add_arc(cx: float, cy: float, rx: float, ry: float, from_deg: float, to_deg: float) -> None:
            for s in range(arc_segs + 1):
                a = math.radians(from_deg + (to_deg - from_deg) * (s / arc_segs))
                raw_pts.append(np.array([cx + rx * math.cos(a), cy + ry * math.sin(a)], dtype=np.float64))

        add_arc(ib_x0, ib_y0, ib_x0 - x_l, ib_y0 - y_b, 270.0, 180.0)
        add_arc(ib_x0, ib_y1, ib_x0 - x_l, y_t - ib_y1, 180.0, 90.0)
        add_arc(ib_x1, ib_y1, x_r - ib_x1, y_t - ib_y1, 90.0, 0.0)
        add_arc(ib_x1, ib_y0, x_r - ib_x1, ib_y0 - y_b, 0.0, -90.0)

        raw = np.stack(raw_pts, axis=0)
        # Resample closed polyline densely (~0.04 m spacing) so nearest-vertex queries
        # match true lateral distance along long straight segments.
        dense: list[np.ndarray] = []
        n = len(raw)
        for i in range(n):
            p0 = raw[i]
            p1 = raw[(i + 1) % n]
            seg_len = float(np.linalg.norm(p1 - p0))
            if seg_len < 1e-5:
                continue
            steps = max(1, int(math.ceil(seg_len / 0.04)))
            for s in range(steps):
                dense.append(p0 + (s / steps) * (p1 - p0))
        return np.stack(dense, axis=0) + np.array(self.mat_offset, dtype=np.float64)

    def spawn_origin_local(self) -> np.ndarray:
        layout = self._layout()
        start = layout["start"]
        _, _, (ob_x0, _, _, _) = self._partition_panels()
        x_l = 0.5 * (ob_x0 + self.inner_barrier_bounds[0])
        return np.array(
            [x_l + self.mat_offset[0], float(start["y"]) + self.mat_offset[1], 0.0],
            dtype=np.float64,
        )

    def function(
        self, difficulty: float, spec: mujoco.MjSpec, rng: np.random.Generator
    ) -> TerrainOutput:
        del difficulty, rng
        body = spec.body("terrain")
        geometries: list[TerrainGeometry] = []
        ox, oy = self.mat_offset

        # Floor box covering the entire patch (wood-tan surround around the 3.20 x 2.80 m mat).
        for box in make_plane(body, self.size, 0.0, center_zero=False):
            geometries.append(TerrainGeometry(geom=box, color=_HOME_FLOOR_RGBA))

        # Printed home-track mat quad (visual only; wheel contact uses the flat floor box).
        if not any(t.type == mujoco.mjtTexture.mjTEXTURE_SKYBOX for t in spec.textures):
            spec.add_texture(
                name="home_skybox",
                type=mujoco.mjtTexture.mjTEXTURE_SKYBOX,
                builtin=mujoco.mjtBuiltin.mjBUILTIN_GRADIENT,
                rgb1=(0.82, 0.85, 0.89),
                rgb2=(0.68, 0.72, 0.78),
                width=256,
                height=256,
            )
        if not any(m.name == "home_mat_mesh" for m in spec.meshes):
            spec.add_texture(
                name="home_mat_tex",
                type=mujoco.mjtTexture.mjTEXTURE_2D,
                file=self.mat_texture_path,
            )
            mat = spec.add_material(name="home_mat_mat")
            mat.textures[mujoco.mjtTextureRole.mjTEXROLE_RGB.value] = "home_mat_tex"
            spec.add_mesh(name="home_mat_mesh", file=self.mat_mesh_path)

        mat_geom = body.add_geom(
            name=f"home_mat_{next(_WALL_SEQ)}",
            type=mujoco.mjtGeom.mjGEOM_MESH,
            meshname="home_mat_mesh",
            material="home_mat_mat",
            pos=(ox, oy, 0.0),
            contype=0,
            conaffinity=0,
            group=1,
        )
        geometries.append(TerrainGeometry(geom=mat_geom, color=None))

        # Modular fence panels (group=0 so lidar and bumper contacts hit them) + dark posts (group=1).
        outer, inner, _ = self._partition_panels()
        posts: dict[tuple[float, float], float] = {}
        for panel in [*outer, *inner]:
            x1, y1 = float(panel["x1"]) + ox, float(panel["y1"]) + oy
            x2, y2 = float(panel["x2"]) + ox, float(panel["y2"]) + oy
            h = float(panel.get("height", 0.35))
            dx, dy = x2 - x1, y2 - y1
            length = math.hypot(dx, dy)
            if length < 1e-4:
                continue
            yaw = math.atan2(dy, dx)
            half_yaw = 0.5 * yaw
            geom = body.add_geom(
                name=f"fence_panel_{next(_WALL_SEQ)}",
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=(0.5 * length, 0.5 * self.wall_thickness, 0.5 * h),
                pos=(0.5 * (x1 + x2), 0.5 * (y1 + y2), 0.5 * h),
                quat=(math.cos(half_yaw), 0.0, 0.0, math.sin(half_yaw)),
            )
            geometries.append(TerrainGeometry(geom=geom, color=_FENCE_PANEL_RGBA))
            posts[(round(x1, 3), round(y1, 3))] = max(posts.get((round(x1, 3), round(y1, 3)), 0.0), h)
            posts[(round(x2, 3), round(y2, 3))] = max(posts.get((round(x2, 3), round(y2, 3)), 0.0), h)

        for (px, py), ph in posts.items():
            post_h = ph + 0.02
            post_geom = body.add_geom(
                name=f"fence_post_{next(_WALL_SEQ)}",
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=(0.009, 0.009, 0.5 * post_h),
                pos=(px, py, 0.5 * post_h),
                contype=0,
                conaffinity=0,
                group=1,
            )
            geometries.append(TerrainGeometry(geom=post_geom, color=_FENCE_POST_RGBA))
            cap_geom = body.add_geom(
                name=f"fence_cap_{next(_WALL_SEQ)}",
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=(0.012, 0.012, 0.011),
                pos=(px, py, post_h),
                contype=0,
                conaffinity=0,
                group=1,
            )
            geometries.append(TerrainGeometry(geom=cap_geom, color=_FENCE_POST_RGBA))

        return TerrainOutput(origin=self.spawn_origin_local(), geometries=geometries)


@dataclass(kw_only=True)
class WCourseTerrainCfg(SubTerrainCfg):
    """W-course gym from ``wcourse-gym.fbx`` (Gen_Road/Curbs/Goals) at SI scale.

    Centreline + spawn + analytic gates come from ``goals.json`` /
    ``centerline.json`` (imported from Gen_Goal-1..N). Visual road/curbs are the
    FBX OBJs; lidar/crash walls stay box loops offset from the centreline.
    Gate geoms are visual-only — crossings are ``goal_reached`` in rewards.
    """

    centerline_path: str = str(_WCOURSE_ASSETS_DIR / "centerline.json")
    tiles_path: str = str(_WCOURSE_ASSETS_DIR / "tiles.json")
    goals_path: str = str(_WCOURSE_ASSETS_DIR / "goals.json")
    road_mesh_path: str = str(_WCOURSE_ASSETS_DIR / "road_ribbon.obj")
    gym_road_path: str = str(_WCOURSE_ASSETS_DIR / "gym_road.obj")
    gym_curb_l_path: str = str(_WCOURSE_ASSETS_DIR / "gym_curb_l.obj")
    gym_curb_r_path: str = str(_WCOURSE_ASSETS_DIR / "gym_curb_r.obj")
    gym_grass_path: str = str(_WCOURSE_ASSETS_DIR / "gym_grass.obj")
    asphalt_tex_path: str = str(_WCOURSE_ASSETS_DIR / "textures" / "asphalt.png")
    curb_tex_path: str = str(_WCOURSE_ASSETS_DIR / "textures" / "curb.png")
    grass_tex_path: str = str(_WCOURSE_ASSETS_DIR / "textures" / "grass.png")
    corridor_width_range: tuple[float, float] = (
        UNITY_WCOURSE_CORRIDOR_M,
        UNITY_WCOURSE_CORRIDOR_M,
    )
    wall_height: float = UNITY_WCOURSE_WALL_H_M
    wall_thickness: float = UNITY_WCOURSE_WALL_T_M
    road_z: float = UNITY_WCOURSE_ROAD_Z_M
    # Prefer the Blender wcourse-gym.fbx visual; kit tiles / ribbon are fallbacks.
    place_kit_meshes: bool = False
    place_road_ribbon: bool = False
    place_gym_fbx: bool = True
    place_gym_grass: bool = True
    # Candy-stripe curb boxes fight the FBX look; keep them as lidar/crash only.
    place_visual_curb_boxes: bool = False
    place_goals: bool = True
    goal_height_m: float = 0.02
    goal_thickness_m: float = 0.025
    goal_cylinder_radius_m: float = 0.02

    def _layout(self) -> dict:
        path = Path(self.centerline_path)
        return _load_wcourse_centerline(str(path), path.stat().st_mtime_ns)

    def goals_local(self) -> list[dict]:
        path = Path(self.goals_path)
        if not path.is_file():
            return []
        return list(json.loads(path.read_text(encoding="utf-8")).get("goals") or [])

    def centerline_local(self, difficulty: float = 0.0) -> np.ndarray:
        del difficulty
        return np.asarray(self._layout()["centerline_local_m"], dtype=np.float64)

    def spawn_origin_local(self) -> np.ndarray:
        origin = np.asarray(self._layout()["spawn_local_m"], dtype=np.float64).copy()
        origin[2] = float(self.road_z)
        return origin

    def _add_kit_meshes(self, spec: mujoco.MjSpec, body: mujoco.MjsBody) -> list[TerrainGeometry]:
        geoms: list[TerrainGeometry] = []
        tiles_file = Path(self.tiles_path)
        if not tiles_file.is_file():
            return geoms
        tiles_doc = json.loads(tiles_file.read_text(encoding="utf-8"))
        shift = np.asarray(self._layout()["origin_shift_m"], dtype=np.float64)
        scale = float(tiles_doc.get("scale_sim_units_per_m", UNITY_WCOURSE_SCALE))

        mesh_files = {
            "Track_Straight": _WCOURSE_ASSETS_DIR / "Track_Straight.obj",
            "Track_Curve_A": _WCOURSE_ASSETS_DIR / "Track_Curve_A.obj",
            "Track_Curve_A_Flipped": _WCOURSE_ASSETS_DIR / "Track_Curve_A_Flipped.obj",
        }
        for kind, path in mesh_files.items():
            if not path.is_file():
                continue
            mesh_name = f"wcourse_{kind.lower()}"
            if not any(m.name == mesh_name for m in spec.meshes):
                spec.add_mesh(name=mesh_name, file=str(path))

        for i, tile in enumerate(tiles_doc.get("tiles") or []):
            if min(tile.get("scale") or [1, 1, 1]) < 0.5:
                continue  # skip thin barrier stubs
            kind = tile["kind"]
            mesh_name = f"wcourse_{kind.lower()}"
            if not any(m.name == mesh_name for m in spec.meshes):
                continue
            ux, uy, uz = tile["pos"]
            # Unity XYZ Y-up → MuJoCo XZY Z-up, then shift into patch-local frame.
            mx = ux / scale - float(shift[0])
            my = uz / scale - float(shift[1])
            mz = uy / scale
            # Unity quat (x,y,z,w) yaw about Y → MuJoCo yaw about Z.
            qx, qy, qz, qw = tile["rot"]
            # Map rotation: Unity Y-up yaw to MuJoCo Z-up yaw (approx for planar tiles).
            yaw = 2.0 * math.atan2(qy, qw)
            half = 0.5 * yaw
            quat = (math.cos(half), 0.0, 0.0, math.sin(half))
            geom = body.add_geom(
                name=f"wcourse_tile_{i}_{next(_WALL_SEQ)}",
                type=mujoco.mjtGeom.mjGEOM_MESH,
                meshname=mesh_name,
                pos=(mx, my, mz),
                quat=quat,
                contype=0,
                conaffinity=0,
                group=1,
            )
            geoms.append(TerrainGeometry(geom=geom, color=None))
        return geoms

    def _add_goals(self, body: mujoco.MjsBody) -> list[TerrainGeometry]:
        """Thin Goal-N stripes across the asphalt (Blender gate lines); crossings in rewards.

        Box local X = travel (thin), local Y = across road (wide) — same as Blender
        Gen_Goal cylinders which span the corridor perpendicular to the path.
        """
        geoms: list[TerrainGeometry] = []
        if not self.place_goals:
            return geoms
        h = self.goal_height_m
        t = self.goal_thickness_m
        half_corridor = 0.5 * self.corridor_width_range[0]
        goals = self.goals_local()
        for i, g in enumerate(goals):
            x, y, _ = g["pos_local_m"]
            nxt = goals[(i + 1) % len(goals)]["pos_local_m"]
            dx = float(nxt[0]) - float(x)
            dy = float(nxt[1]) - float(y)
            # Prefer travel-to-next; fall back to stored yaw from the FBX export.
            if abs(dx) + abs(dy) > 1e-4:
                yaw = math.atan2(dy, dx)
            else:
                yaw = float(g.get("yaw", 0.0))
            half_yaw = 0.5 * yaw
            half_w = min(float(g.get("half_width_m", half_corridor)), half_corridor)
            geom = body.add_geom(
                name=f"goal_{int(g['index'])}_{next(_WALL_SEQ)}",
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=(t, half_w, 0.5 * h),
                pos=(float(x), float(y), 0.5 * h + 0.032),
                quat=(math.cos(half_yaw), 0.0, 0.0, math.sin(half_yaw)),
                contype=0,
                conaffinity=0,
                group=1,
            )
            geoms.append(TerrainGeometry(geom=geom, color=_GOAL_RGBA))
        return geoms

    def _ensure_gym_materials(self, spec: mujoco.MjSpec) -> None:
        """Kit textures from wcourse-gym.fbx (asphalt / curb / grass PNGs)."""
        specs = (
            ("wcourse_asphalt_tex", "wcourse_asphalt_mat", self.asphalt_tex_path),
            ("wcourse_curb_tex", "wcourse_curb_mat", self.curb_tex_path),
            ("wcourse_grass_tex", "wcourse_grass_mat", self.grass_tex_path),
        )
        existing_tex = {t.name for t in spec.textures}
        existing_mat = {m.name for m in spec.materials}
        for tex_name, mat_name, path in specs:
            if not Path(path).is_file():
                continue
            if tex_name not in existing_tex:
                spec.add_texture(
                    name=tex_name,
                    type=mujoco.mjtTexture.mjTEXTURE_2D,
                    file=path,
                )
                existing_tex.add(tex_name)
            if mat_name not in existing_mat:
                mat = spec.add_material(name=mat_name)
                mat.textures[mujoco.mjtTextureRole.mjTEXROLE_RGB.value] = tex_name
                existing_mat.add(mat_name)

    def _add_visual_mesh(
        self,
        spec: mujoco.MjSpec,
        body: mujoco.MjsBody,
        *,
        path: Path,
        mesh_name: str,
        material: str | None,
        rgba: tuple[float, float, float, float] | None,
    ) -> list[TerrainGeometry]:
        geoms: list[TerrainGeometry] = []
        if not path.is_file():
            return geoms
        if not any(m.name == mesh_name for m in spec.meshes):
            spec.add_mesh(
                name=mesh_name,
                file=str(path),
                inertia=mujoco.mjtMeshInertia.mjMESH_INERTIA_SHELL,
            )
        use_mat = material if material and any(m.name == material for m in spec.materials) else None
        kwargs = dict(
            name=f"{mesh_name}_{next(_WALL_SEQ)}",
            type=mujoco.mjtGeom.mjGEOM_MESH,
            meshname=mesh_name,
            pos=(0.0, 0.0, 0.0),
            contype=0,
            conaffinity=0,
            group=1,
        )
        if use_mat:
            kwargs["material"] = use_mat
        geom = body.add_geom(**kwargs)
        # Textured geoms: leave color=None so mjlab doesn't overwrite the material.
        geoms.append(TerrainGeometry(geom=geom, color=None if use_mat else rgba))
        return geoms

    def _add_gym_fbx(self, spec: mujoco.MjSpec, body: mujoco.MjsBody) -> list[TerrainGeometry]:
        """Textured road / curb / grass from ``wcourse-gym.fbx`` (no contact)."""
        geoms: list[TerrainGeometry] = []
        if not self.place_gym_fbx:
            return geoms
        self._ensure_gym_materials(spec)
        if self.place_gym_grass:
            geoms.extend(
                self._add_visual_mesh(
                    spec,
                    body,
                    path=Path(self.gym_grass_path),
                    mesh_name="wcourse_gym_grass",
                    material="wcourse_grass_mat",
                    rgba=_GRASS_RGBA,
                )
            )
        geoms.extend(
            self._add_visual_mesh(
                spec,
                body,
                path=Path(self.gym_road_path),
                mesh_name="wcourse_gym_road",
                material="wcourse_asphalt_mat",
                rgba=_ROAD_RGBA,
            )
        )
        geoms.extend(
            self._add_visual_mesh(
                spec,
                body,
                path=Path(self.gym_curb_l_path),
                mesh_name="wcourse_gym_curb_l",
                material="wcourse_curb_mat",
                rgba=_FBX_CURB_RGBA,
            )
        )
        geoms.extend(
            self._add_visual_mesh(
                spec,
                body,
                path=Path(self.gym_curb_r_path),
                mesh_name="wcourse_gym_curb_r",
                material="wcourse_curb_mat",
                rgba=_FBX_CURB_RGBA,
            )
        )
        return geoms

    def _add_road_ribbon(self, spec: mujoco.MjSpec, body: mujoco.MjsBody) -> list[TerrainGeometry]:
        geoms: list[TerrainGeometry] = []
        path = Path(self.road_mesh_path)
        if not self.place_road_ribbon or not path.is_file():
            return geoms
        mesh_name = "wcourse_road_ribbon"
        if not any(m.name == mesh_name for m in spec.meshes):
            # Flat asphalt strip has ~zero volume; shell inertia avoids compile error.
            spec.add_mesh(
                name=mesh_name,
                file=str(path),
                inertia=mujoco.mjtMeshInertia.mjMESH_INERTIA_SHELL,
            )
        geom = body.add_geom(
            name=f"wcourse_road_{next(_WALL_SEQ)}",
            type=mujoco.mjtGeom.mjGEOM_MESH,
            meshname=mesh_name,
            pos=(0.0, 0.0, 0.0),
            contype=0,
            conaffinity=0,
            group=1,
        )
        geoms.append(TerrainGeometry(geom=geom, color=_ROAD_RGBA))
        return geoms

    def _add_curb_loop(
        self,
        body: mujoco.MjsBody,
        loop_pts: np.ndarray,
    ) -> list[TerrainGeometry]:
        """Curb collision/lidar boxes (hidden + shadow-free in group 4 unless visual)."""
        geoms: list[TerrainGeometry] = []
        n = len(loop_pts)
        # Subsample to ~0.06 m segments so walls hug tight curves cleanly.
        step = max(1, int(round(0.06 / max(float(np.mean(np.linalg.norm(np.diff(loop_pts, axis=0), axis=1))), 1e-3))))
        idxs = list(range(0, n, step))
        if idxs[-1] % n != 0:
            idxs.append(n)
        for k, i in enumerate(idxs[:-1]):
            j = idxs[k + 1] % n if idxs[k + 1] >= n else idxs[k + 1]
            if j == i:
                continue
            p0 = loop_pts[i % n]
            p1 = loop_pts[j % n]
            seg = p1 - p0
            length = float(np.linalg.norm(seg))
            if length < 1e-4:
                continue
            mid = 0.5 * (p0 + p1)
            yaw = math.atan2(float(seg[1]), float(seg[0]))
            half_yaw = 0.5 * yaw
            if self.place_visual_curb_boxes:
                rgba = _CURB_RED_RGBA if (k % 2 == 0) else _CURB_WHITE_RGBA
                group = 0
            else:
                # Collision / lidar only in group 4: hidden from camera & shadow map,
                # opaque alpha so mujoco_warp raycasting hits reliably.
                rgba = (0.15, 0.15, 0.16, 1.0)
                group = 4
            geom = body.add_geom(
                name=f"curb_{next(_WALL_SEQ)}",
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=(0.5 * length + 0.5 * self.wall_thickness, 0.5 * self.wall_thickness, 0.5 * self.wall_height),
                pos=(float(mid[0]), float(mid[1]), float(self.road_z) + 0.5 * self.wall_height),
                quat=(math.cos(half_yaw), 0.0, 0.0, math.sin(half_yaw)),
                group=group,
            )
            geoms.append(TerrainGeometry(geom=geom, color=rgba))
        return geoms

    def function(
        self, difficulty: float, spec: mujoco.MjSpec, rng: np.random.Generator
    ) -> TerrainOutput:
        del rng
        body = spec.body("terrain")
        geometries: list[TerrainGeometry] = []

        # Fallback green surround only when the textured FBX grass mesh isn't active
        # (otherwise both sit at z = 0.0 and z-fight from the top-down camera).
        if not (self.place_gym_fbx and self.place_gym_grass and Path(self.gym_grass_path).is_file()):
            for box in make_plane(body, self.size, 0.0, center_zero=False):
                box.contype = 0
                box.conaffinity = 0
                geometries.append(TerrainGeometry(geom=box, color=_GRASS_RGBA))

        # Invisible collision-only road surface at road_z = 0.03 m matching gym_road.obj.
        for road_col in make_plane(body, self.size, float(self.road_z), center_zero=False):
            road_col.group = 3
            geometries.append(TerrainGeometry(geom=road_col, color=None))

        geometries.extend(self._add_gym_fbx(spec, body))
        geometries.extend(self._add_road_ribbon(spec, body))
        if self.place_kit_meshes:
            geometries.extend(self._add_kit_meshes(spec, body))
        geometries.extend(self._add_goals(body))

        corridor_w = self.corridor_width_range[0] + float(difficulty) * (
            self.corridor_width_range[1] - self.corridor_width_range[0]
        )
        half_w = 0.5 * corridor_w
        # Flush inner wall face with road edge (+half_w / -half_w) instead of straddling it.
        wall_offset = half_w + 0.5 * self.wall_thickness
        centerline = self.centerline_local(difficulty)
        inner_wall = _offset_closed_polyline(centerline, +wall_offset)
        outer_wall = _offset_closed_polyline(centerline, -wall_offset)
        geometries.extend(self._add_curb_loop(body, inner_wall))
        geometries.extend(self._add_curb_loop(body, outer_wall))
        return TerrainOutput(origin=self.spawn_origin_local(), geometries=geometries)
