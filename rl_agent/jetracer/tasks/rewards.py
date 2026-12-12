"""Reward functions and track centerline queries for JetRacer track driving."""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
import torch

from mjlab.entity import Entity
from mjlab.sensor import RayCastSensor
from mjlab.utils.lab_api.math import quat_apply

from .track_terrain import (
    HomeTrackTerrainCfg,
    TrackLoopTerrainCfg,
    WCourseTerrainCfg,
    centerline_tangents,
)

if TYPE_CHECKING:
    from mjlab.envs import ManagerBasedRlEnv


def _ensure_track_cache(env: ManagerBasedRlEnv) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Build per-env world-frame centerline ``[B, P, 2]``, unit tangents ``[B, P, 2]``,
    and corridor half-width ``[B]``."""
    cache = getattr(env, "_jetracer_track_cache", None)
    if cache is not None:
        return cache

    terrain = env.scene.terrain
    assert terrain is not None and terrain.cfg.terrain_generator is not None
    gen_cfg = terrain.cfg.terrain_generator
    sub_cfgs = list(gen_cfg.sub_terrains.values())
    num_rows, num_cols = terrain.terrain_origins.shape[:2]

    origins_rc = terrain.terrain_origins  # [R, C, 3]
    pts_grid = []
    tang_grid = []
    halfw_grid = []
    lower, upper = gen_cfg.difficulty_range
    for r in range(num_rows):
        row_pts = []
        row_tang = []
        row_hw = []
        t = r / max(num_rows - 1, 1)
        diff = lower + (upper - lower) * t
        for c in range(num_cols):
            sub_cfg = sub_cfgs[min(c, len(sub_cfgs) - 1)]
            assert isinstance(
                sub_cfg, (TrackLoopTerrainCfg, HomeTrackTerrainCfg, WCourseTerrainCfg)
            )
            local_pts = sub_cfg.centerline_local(diff)
            local_origin = sub_cfg.spawn_origin_local()[:2]
            rel_pts = local_pts - local_origin
            world_origin = origins_rc[r, c, :2].cpu().numpy()
            w_pts = rel_pts + world_origin
            corridor_w = sub_cfg.corridor_width_range[0] + float(diff) * (
                sub_cfg.corridor_width_range[1] - sub_cfg.corridor_width_range[0]
            )
            row_pts.append(w_pts)
            row_tang.append(centerline_tangents(w_pts))
            row_hw.append(0.5 * corridor_w)
        pts_grid.append(row_pts)
        tang_grid.append(row_tang)
        halfw_grid.append(row_hw)

    pts_t = torch.tensor(np.array(pts_grid), device=env.device, dtype=torch.float32)
    tang_t = torch.tensor(np.array(tang_grid), device=env.device, dtype=torch.float32)
    hw_t = torch.tensor(np.array(halfw_grid), device=env.device, dtype=torch.float32)
    env_pts = pts_t[terrain.terrain_levels, terrain.terrain_types]
    env_tang = tang_t[terrain.terrain_levels, terrain.terrain_types]
    env_hw = hw_t[terrain.terrain_levels, terrain.terrain_types]
    cache = (env_pts, env_tang, env_hw)
    setattr(env, "_jetracer_track_cache", cache)
    return cache


def _nearest_centerline(env: ManagerBasedRlEnv) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Return ``(nearest_tangent [B, 2], lateral_dist [B], corridor_half_w [B])``."""
    env_pts, env_tang, env_hw = _ensure_track_cache(env)
    robot: Entity = env.scene["robot"]
    pos_xy = robot.data.root_link_pos_w[:, :2]
    diff = env_pts - pos_xy.unsqueeze(1)
    dist_sq = (diff * diff).sum(dim=-1)
    idx = dist_sq.argmin(dim=-1)
    batch = torch.arange(env.num_envs, device=env.device)
    tang = env_tang[batch, idx]
    lat_dist = torch.sqrt(dist_sq[batch, idx].clamp(min=0.0))
    return tang, lat_dist, env_hw


def track_progress_vel(env: ManagerBasedRlEnv, target_speed: float = 1.5) -> torch.Tensor:
    """Reward forward velocity projected onto the track centerline tangent (capped)."""
    robot: Entity = env.scene["robot"]
    tang, _, _ = _nearest_centerline(env)
    vel_xy = robot.data.root_link_lin_vel_w[:, :2]
    v_along = (vel_xy * tang).sum(dim=-1)
    return torch.clamp(v_along, min=-0.5, max=target_speed) / max(target_speed, 1e-3)


def track_heading_alignment(env: ManagerBasedRlEnv) -> torch.Tensor:
    """Cosine alignment of car +X axis with the track centerline tangent in [0, 1]."""
    robot: Entity = env.scene["robot"]
    tang, _, _ = _nearest_centerline(env)
    x_unit = torch.tensor([1.0, 0.0, 0.0], device=env.device).expand(env.num_envs, 3)
    fwd_w = quat_apply(robot.data.root_link_quat_w, x_unit)[:, :2]
    fwd_w = fwd_w / fwd_w.norm(dim=-1, keepdim=True).clamp(min=1e-6)
    cos_err = (fwd_w * tang).sum(dim=-1)
    return torch.clamp(cos_err, min=0.0)


def centerline_offset_l2(env: ManagerBasedRlEnv) -> torch.Tensor:
    """Squared lateral distance from track centerline."""
    _, lat_dist, _ = _nearest_centerline(env)
    return lat_dist * lat_dist


def _ensure_goal_cache(env: ManagerBasedRlEnv):
    """Per-env goal positions ``[B,G,2]``, travel normals ``[B,G,2]``, half-widths ``[B,G]``.

    Built from ``WCourseTerrainCfg.goals_local()`` (Unity Goal-1..N). Returns
    ``None`` when the active terrain has no goals (oval / home).
    """
    cache = getattr(env, "_jetracer_goal_cache", None)
    if cache is not None:
        return cache

    terrain = env.scene.terrain
    assert terrain is not None and terrain.cfg.terrain_generator is not None
    gen_cfg = terrain.cfg.terrain_generator
    sub_cfgs = list(gen_cfg.sub_terrains.values())
    num_rows, num_cols = terrain.terrain_origins.shape[:2]
    origins_rc = terrain.terrain_origins

    # Find a W-course sub-terrain with goals; others get empty tensors.
    sample_goals: list[dict] = []
    for sub_cfg in sub_cfgs:
        if isinstance(sub_cfg, WCourseTerrainCfg):
            sample_goals = sub_cfg.goals_local()
            if sample_goals:
                break
    if not sample_goals:
        setattr(env, "_jetracer_goal_cache", None)
        return None

    g_count = len(sample_goals)
    pts_grid = []
    nrm_grid = []
    hw_grid = []
    for r in range(num_rows):
        row_pts, row_n, row_hw = [], [], []
        for c in range(num_cols):
            sub_cfg = sub_cfgs[min(c, len(sub_cfgs) - 1)]
            goals = sub_cfg.goals_local() if isinstance(sub_cfg, WCourseTerrainCfg) else []
            local_origin = (
                sub_cfg.spawn_origin_local()[:2]
                if isinstance(sub_cfg, (TrackLoopTerrainCfg, HomeTrackTerrainCfg, WCourseTerrainCfg))
                else np.zeros(2)
            )
            world_origin = origins_rc[r, c, :2].cpu().numpy()
            if not goals:
                pts = np.zeros((g_count, 2), dtype=np.float64)
                nrm = np.zeros((g_count, 2), dtype=np.float64)
                hw = np.zeros(g_count, dtype=np.float64)
            else:
                pts = np.array([g["pos_local_m"][:2] for g in goals], dtype=np.float64)
                pts = pts - local_origin + world_origin
                # Travel normal: toward the next goal (wrap). Fallback to stored yaw.
                nrm = np.zeros_like(pts)
                hw = np.array([float(g.get("half_width_m", 0.55)) for g in goals], dtype=np.float64)
                for i, g in enumerate(goals):
                    nxt = pts[(i + 1) % len(pts)]
                    delta = nxt - pts[i]
                    norm = float(np.linalg.norm(delta))
                    if norm < 1e-4:
                        yaw = float(g.get("yaw", 0.0))
                        nrm[i] = (math.cos(yaw), math.sin(yaw))
                    else:
                        nrm[i] = delta / norm
            row_pts.append(pts)
            row_n.append(nrm)
            row_hw.append(hw)
        pts_grid.append(row_pts)
        nrm_grid.append(row_n)
        hw_grid.append(row_hw)

    pts_t = torch.tensor(np.array(pts_grid), device=env.device, dtype=torch.float32)
    nrm_t = torch.tensor(np.array(nrm_grid), device=env.device, dtype=torch.float32)
    hw_t = torch.tensor(np.array(hw_grid), device=env.device, dtype=torch.float32)
    env_pts = pts_t[terrain.terrain_levels, terrain.terrain_types]
    env_nrm = nrm_t[terrain.terrain_levels, terrain.terrain_types]
    env_hw = hw_t[terrain.terrain_levels, terrain.terrain_types]
    cache = (env_pts, env_nrm, env_hw)
    setattr(env, "_jetracer_goal_cache", cache)
    # Per-env sequential goal state (reset each episode).
    n = env.num_envs
    setattr(env, "_jetracer_next_goal", torch.zeros(n, device=env.device, dtype=torch.long))
    setattr(env, "_jetracer_goals_reached", torch.zeros(n, device=env.device, dtype=torch.float32))
    setattr(env, "_jetracer_prev_goal_signed", torch.zeros(n, device=env.device, dtype=torch.float32))
    setattr(env, "_jetracer_steps_since_goal", torch.zeros(n, device=env.device, dtype=torch.float32))
    setattr(env, "_jetracer_prev_ep_len", torch.ones(n, device=env.device, dtype=torch.long))
    return cache


def _reset_goal_state(env: ManagerBasedRlEnv) -> None:
    """Clear sequential goal counters on environments that just reset."""
    if not hasattr(env, "_jetracer_next_goal"):
        return
    ep_len = env.episode_length_buf
    just_reset = ep_len <= env._jetracer_prev_ep_len
    env._jetracer_prev_ep_len = ep_len.clone()
    if not just_reset.any():
        return
    # Seed next_goal to the nearest gate ahead of each env's spawn pose so
    # custom starting locations anywhere on the track track gates immediately.
    cache = _ensure_goal_cache(env)
    if cache is None:
        return
    env_pts, env_nrm, _ = cache
    g_count = env_pts.shape[1]
    robot: Entity = env.scene["robot"]
    pos = robot.data.root_link_pos_w[:, :2]
    delta = pos.unsqueeze(1) - env_pts
    dist_sq = (delta * delta).sum(dim=-1)
    near = dist_sq.argmin(dim=-1)
    batch = torch.arange(env.num_envs, device=env.device)
    signed_near = ((pos - env_pts[batch, near]) * env_nrm[batch, near]).sum(dim=-1)
    next_goal = torch.where(signed_near >= 0.0, (near + 1) % g_count, near)
    env._jetracer_next_goal[just_reset] = next_goal[just_reset]
    env._jetracer_goals_reached[just_reset] = 0.0
    env._jetracer_steps_since_goal[just_reset] = 0.0
    gpos = env_pts[batch, next_goal]
    gnrm = env_nrm[batch, next_goal]
    signed = ((pos - gpos) * gnrm).sum(dim=-1)
    env._jetracer_prev_goal_signed[just_reset] = signed[just_reset]


def goal_cross_bonus(
    crossed: torch.Tensor, steps_including_this: torch.Tensor, quickness_ref: float = 0.0
) -> torch.Tensor:
    """Unity Goal-count speed v4 success bonus, else 0.

    ``quickness_ref`` 0 returns 1 on a crossing (the historical sparse gate).
    Otherwise ``0.5 + 0.5 * max(0, 1 - steps / quickness_ref)``, which is
    ``GOAL_BONUS * (0.5 + 0.5 * quickness)`` with ``GOAL_BONUS = 1`` and
    ``QUICKNESS_REF = 100`` in the roboracer design.
    """
    out = crossed.to(dtype=torch.float32)
    if float(quickness_ref) > 0.0:
        quickness = torch.clamp(
            1.0 - steps_including_this.to(dtype=torch.float32) / float(quickness_ref), min=0.0
        )
        out = out * (0.5 + 0.5 * quickness)
    return out


def goal_reached(env: ManagerBasedRlEnv, quickness_ref: float = 0.0) -> torch.Tensor:
    """Sparse gate bonus when the car crosses the next Unity Goal-N gate.

    Goals are ordered Goal-1..N from ``w-course-jetracer``. Crossing requires
    the car to pass the gate plane (signed-distance flip from negative to
    non-negative along the forward travel normal) while within the gate's
    lateral half-width — the mjlab analogue of Unity's trigger +
    ``reward_success``. ``quickness_ref`` 0 returns 1.0 on a crossing; a
    positive value uses the Goal-count v4 quickness scale (100 in that
    design). Updates ``env._jetracer_goals_reached`` (crossing count, not the
    scaled bonus) and ``env._jetracer_steps_since_goal``.
    """
    step = _goal_step(env)
    if step is None:
        return torch.zeros(env.num_envs, device=env.device, dtype=torch.float32)
    crossed, steps = step
    return goal_cross_bonus(crossed, steps, quickness_ref)


def goals_crossed(env: ManagerBasedRlEnv) -> torch.Tensor:
    """1.0 on the step the car crosses its next gate, else 0 (``[B]``).

    For a ``MetricsTermCfg(reduce="sum")``: mjlab logs the per-episode total
    as ``Episode_Metrics/<term>`` on reset. Shares ``_goal_step`` with
    ``goal_reached``, so it counts the same crossings whether or not the
    reward design keeps that term. Zeros on tracks without gates.
    """
    step = _goal_step(env)
    if step is None:
        return torch.zeros(env.num_envs, device=env.device, dtype=torch.float32)
    return step[0].to(dtype=torch.float32)


def _goal_step(env: ManagerBasedRlEnv) -> tuple[torch.Tensor, torch.Tensor] | None:
    """Advance the sequential gate state once per env step.

    Returns ``(crossed [B] bool, steps_including_this [B])``, or ``None`` when
    the track has no gates. Memoised on ``env.common_step_counter`` so the
    reward term and the metric term can both call it in one step without
    advancing the gates twice.
    """
    cache = _ensure_goal_cache(env)
    if cache is None:
        return None
    key = getattr(env, "common_step_counter", None)
    memo = getattr(env, "_jetracer_goal_step_memo", None)
    if key is not None and memo is not None and memo[0] == key:
        return memo[1], memo[2]

    n = env.num_envs
    _reset_goal_state(env)
    env_pts, env_nrm, env_hw = cache
    g_count = env_pts.shape[1]
    robot: Entity = env.scene["robot"]
    pos = robot.data.root_link_pos_w[:, :2]
    batch = torch.arange(n, device=env.device)
    idx = env._jetracer_next_goal % g_count
    gpos = env_pts[batch, idx]
    gnrm = env_nrm[batch, idx]
    half_w = env_hw[batch, idx]

    delta = pos - gpos
    signed = (delta * gnrm).sum(dim=-1)
    # Lateral distance in the gate plane (perpendicular to travel normal).
    lat = torch.linalg.vector_norm(delta - signed.unsqueeze(-1) * gnrm, dim=-1)
    prev = env._jetracer_prev_goal_signed
    # gnrm points forward toward the next gate: behind gate is < 0, past gate is >= 0.
    crossed = (prev < 0.0) & (signed >= 0.0) & (lat <= half_w)

    # steps_since_goal counts completed steps since the last gate, so the
    # crossing step itself is +1 (Unity's steps_since_last_goal at success).
    steps = env._jetracer_steps_since_goal + 1.0
    env._jetracer_goals_reached = env._jetracer_goals_reached + crossed.float()
    env._jetracer_steps_since_goal = torch.where(
        crossed, torch.zeros_like(env._jetracer_steps_since_goal), env._jetracer_steps_since_goal + 1.0
    )
    new_idx = torch.where(crossed, (idx + 1) % g_count, idx)
    env._jetracer_next_goal = new_idx
    if crossed.any():
        new_signed = ((pos - env_pts[batch, new_idx]) * env_nrm[batch, new_idx]).sum(dim=-1)
        env._jetracer_prev_goal_signed = torch.where(crossed, new_signed, signed)
    else:
        env._jetracer_prev_goal_signed = signed
    env._jetracer_goal_step_memo = (key, crossed, steps)
    return crossed, steps


def goal_time_cost(env: ManagerBasedRlEnv, cost_per_step: float = 0.0073) -> torch.Tensor:
    """Per-step time cost between goals (Unity Goal-count speed v4 analogue).

    Returns ``cost_per_step`` every step. The reward manager multiplies
    ``weight * value * dt`` (``dt = 0.02``), so weight ``-50`` with
    ``cost_per_step`` 0.0073 is Unity's ``-0.0073`` per step. Weight ``-1``
    is fifty times smaller than that.
    """
    _ = env
    return torch.full((env.num_envs,), float(cost_per_step), device=env.device, dtype=torch.float32)


def wall_clearance_penalty(
    env: ManagerBasedRlEnv, sensor_name: str = "lidar", margin_m: float = 0.22
) -> torch.Tensor:
    """Smooth penalty when the nearest lidar ray is closer than ``margin_m``."""
    sensor: RayCastSensor = env.scene[sensor_name]
    dist = sensor.data.distances
    valid = torch.where(dist < 0, torch.full_like(dist, sensor.cfg.max_distance), dist)
    min_d = valid.min(dim=-1).values
    return torch.clamp(margin_m - min_d, min=0.0) / max(margin_m, 1e-3)
