"""Custom MDP components for JetRacer: 29-ray 2D lidar, shared throttle/steer
actions, centerline track geometry queries, observations, and dense rewards."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import TYPE_CHECKING

import mujoco
import torch

from mjlab.entity import Entity
from mjlab.envs import mdp as envs_mdp
from mjlab.managers import SceneEntityCfg
from mjlab.managers.action_manager import ActionTerm, ActionTermCfg
from mjlab.sensor import RayCastSensor

from .rewards import (
    _ensure_goal_cache,
    _ensure_track_cache,
    _nearest_centerline,
    centerline_offset_l2,
    goal_reached,
    goal_time_cost,
    goals_crossed,
    track_heading_alignment,
    track_progress_vel,
    wall_clearance_penalty,
)

if TYPE_CHECKING:
    from mjlab.envs import ManagerBasedRlEnv


# Exact 29 horizontal angles matching Unity CarController.cs (deg, left -> right).
LIDAR_ANGLES_DEG: tuple[float, ...] = (
    -90.0, -60.0, -30.0,
    -27.5, -25.0, -22.5, -20.0, -17.5, -15.0, -12.5, -10.0, -7.5, -5.0, -2.5,
    0.0,
    2.5, 5.0, 7.5, 10.0, 12.5, 15.0, 17.5, 20.0, 22.5, 25.0, 27.5,
    30.0, 60.0, 90.0,
)


@dataclass
class Lidar2DPatternCfg:
    """Horizontal 2D lidar ray pattern in the frame's XY plane (+X forward)."""

    angles_deg: tuple[float, ...] = LIDAR_ANGLES_DEG

    def generate_rays(
        self, mj_model: mujoco.MjModel | None, device: str
    ) -> tuple[torch.Tensor, torch.Tensor]:
        del mj_model
        # In MuJoCo (+X forward, +Y left), left = +yaw, right = -yaw.
        yaws = torch.tensor([-math.radians(a) for a in self.angles_deg], device=device, dtype=torch.float32)
        dirs = torch.stack([torch.cos(yaws), torch.sin(yaws), torch.zeros_like(yaws)], dim=-1)
        offsets = torch.zeros_like(dirs)
        return offsets, dirs


# ---------------------------------------------------------------------------
# 2-D Car Actions (1 throttle + 1 steer -> 2 joints each)
# ---------------------------------------------------------------------------

class _SharedJointAction(ActionTerm):
    """Broadcast a 1-D policy action to a group of symmetric joints."""

    _entity: Entity

    def __init__(self, cfg: _SharedJointActionCfg, env: ManagerBasedRlEnv):
        super().__init__(cfg=cfg, env=env)
        target_ids, target_names = self._entity.find_joints_by_actuator_names(cfg.actuator_names)
        if not target_ids:
            raise ValueError(f"No joints matched actuator_names={cfg.actuator_names!r}")
        self._target_ids = torch.tensor(target_ids, device=self.device, dtype=torch.long)
        self._target_names = target_names
        self._raw_actions = torch.zeros(self.num_envs, 1, device=self.device)
        self._processed = torch.zeros(self.num_envs, 1, device=self.device)

    @property
    def action_dim(self) -> int:
        return 1

    @property
    def raw_action(self) -> torch.Tensor:
        return self._raw_actions

    def process_actions(self, actions: torch.Tensor) -> None:
        self._raw_actions[:] = actions
        val = self._raw_actions * self.cfg.scale + self.cfg.offset
        if self.cfg.clip is not None:
            val = torch.clamp(val, min=self.cfg.clip[0], max=self.cfg.clip[1])
        self._processed[:] = val

    def reset(self, env_ids: torch.Tensor | slice | None = None) -> None:
        self._raw_actions[env_ids] = 0.0


@dataclass(kw_only=True)
class _SharedJointActionCfg(ActionTermCfg):
    actuator_names: tuple[str, ...]
    scale: float = 1.0
    offset: float = 0.0
    clip: tuple[float, float] | None = None


@dataclass(kw_only=True)
class SharedSteerActionCfg(_SharedJointActionCfg):
    def build(self, env: ManagerBasedRlEnv) -> SharedSteerAction:
        return SharedSteerAction(self, env)


class SharedSteerAction(_SharedJointAction):
    def apply_actions(self) -> None:
        targets = self._processed.expand(-1, len(self._target_ids))
        self._entity.set_joint_position_target(targets, joint_ids=self._target_ids)


@dataclass(kw_only=True)
class SharedDriveActionCfg(_SharedJointActionCfg):
    def build(self, env: ManagerBasedRlEnv) -> SharedDriveAction:
        return SharedDriveAction(self, env)


class SharedDriveAction(_SharedJointAction):
    def apply_actions(self) -> None:
        targets = self._processed.expand(-1, len(self._target_ids))
        self._entity.set_joint_velocity_target(targets, joint_ids=self._target_ids)


# ---------------------------------------------------------------------------
# Observations
# ---------------------------------------------------------------------------

def car_speed(env: ManagerBasedRlEnv) -> torch.Tensor:
    """Planar forward speed (m/s) in body frame, shape [B, 1]."""
    robot: Entity = env.scene["robot"]
    return robot.data.root_link_lin_vel_b[:, 0:1]


def car_sideslip(env: ManagerBasedRlEnv) -> torch.Tensor:
    """Normalized sideslip angle atan2(vy, vx) / pi in [-1, 1], shape [B, 1]."""
    robot: Entity = env.scene["robot"]
    v_b = robot.data.root_link_lin_vel_b
    speed_xy = torch.hypot(v_b[:, 0], v_b[:, 1])
    angle = torch.atan2(v_b[:, 1], v_b[:, 0].clamp(min=1e-3)) / math.pi
    return torch.where(speed_xy > 0.05, angle, torch.zeros_like(angle)).unsqueeze(-1)


def car_yaw_rate(env: ManagerBasedRlEnv) -> torch.Tensor:
    """Body-frame yaw rate (rad/s), shape [B, 1]."""
    robot: Entity = env.scene["robot"]
    return robot.data.root_link_ang_vel_b[:, 2:3]


def lidar_scan(env: ManagerBasedRlEnv, sensor_name: str = "lidar") -> torch.Tensor:
    """Normalized lidar distances in [0, 1], shape [B, 29]. Misses become 1.0."""
    sensor: RayCastSensor = env.scene[sensor_name]
    dist = sensor.data.distances
    max_d = sensor.cfg.max_distance
    filled = torch.where(dist < 0, torch.full_like(dist, max_d), dist)
    return (filled / max_d).clamp(0.0, 1.0)


def track_boundary_crash(env: ManagerBasedRlEnv, car_margin_m: float = 0.09) -> torch.Tensor:
    """Terminate when car center enters within ``car_margin_m`` of the track wall."""
    _, lat_dist, half_w = _nearest_centerline(env)
    return lat_dist >= (half_w - car_margin_m)


# Plan-view outline of the collision geoms in base_link (rear axle) frame, from
# assets/jetracer.xml: rear tyre back edge x=-0.032, chassis box nose x=0.209,
# wheel outer faces y=+-0.096.
CAR_FOOTPRINT_XY: tuple[tuple[float, float], ...] = (
    (-0.032, -0.096),
    (-0.032, 0.096),
    (0.209, 0.096),
    (0.209, -0.096),
)


def curb_contact(env: ManagerBasedRlEnv, pad_m: float = 0.005) -> torch.Tensor:
    """True on the first step any corner of the car reaches the curb.

    The W-course curb collision boxes sit flush with the road edge, ``half_w``
    from the centreline, so a corner at lateral distance >= ``half_w - pad_m``
    is touching it. Unlike ``wall_contact`` (chassis and lidar geoms only) this
    covers the wheels, and it needs no contact force.
    """
    env_pts, _, env_hw = _ensure_track_cache(env)
    robot: Entity = env.scene["robot"]
    pos = robot.data.root_link_pos_w[:, :2]
    w, x, y, z = robot.data.root_link_quat_w.unbind(-1)
    yaw = torch.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))
    c, s = torch.cos(yaw).unsqueeze(-1), torch.sin(yaw).unsqueeze(-1)
    fp = torch.tensor(CAR_FOOTPRINT_XY, device=pos.device, dtype=pos.dtype)
    corners = pos.unsqueeze(1) + torch.stack(
        (c * fp[:, 0] - s * fp[:, 1], s * fp[:, 0] + c * fp[:, 1]), dim=-1
    )  # [B, 4, 2]
    lat = torch.cdist(corners, env_pts.to(pos.dtype)).min(dim=-1).values  # [B, 4]
    return (lat >= (env_hw.unsqueeze(-1) - float(pad_m))).any(dim=-1)


def stall_timeout(
    env: ManagerBasedRlEnv, speed_mps: float = 0.15, hold_s: float = 1.0
) -> torch.Tensor:
    """True after planar speed stays under ``speed_mps`` for ``hold_s`` seconds.

    Wire with ``time_out=True`` so this is a timeout, not a crash, and the
    termination penalty does not fire. The counter clears when the episode
    length drops (reset) and whenever the car is moving.
    """
    robot: Entity = env.scene["robot"]
    vel = robot.data.root_link_lin_vel_b
    speed = torch.hypot(vel[:, 0], vel[:, 1])
    n = env.num_envs
    ep_len = env.episode_length_buf
    counter = getattr(env, "_jetracer_stall_steps", None)
    prev_ep = getattr(env, "_jetracer_stall_prev_ep_len", None)
    if (
        counter is None
        or counter.shape[0] != n
        or prev_ep is None
        or prev_ep.shape[0] != n
    ):
        counter = torch.zeros(n, device=env.device)
        prev_ep = torch.ones(n, device=env.device, dtype=ep_len.dtype)
    just_reset = ep_len <= prev_ep
    hold_steps = max(1, int(round(float(hold_s) / max(float(env.step_dt), 1e-6))))
    moving = speed >= float(speed_mps)
    counter = torch.where(just_reset | moving, torch.zeros_like(counter), counter + 1.0)
    env._jetracer_stall_steps = counter
    env._jetracer_stall_prev_ep_len = ep_len.clone()
    return counter >= float(hold_steps)


def reset_car_on_track(
    env: ManagerBasedRlEnv,
    env_ids: torch.Tensor | slice | None,
    pose_range: dict[str, tuple[float, float]],
    velocity_range: dict[str, tuple[float, float]] | None = None,
    start_mode: str = "spawn",
    start_positions: list[float] | tuple[float, ...] | None = None,
    start_jitter_xy: float = 0.03,
    start_jitter_yaw: float = 0.05,
    asset_cfg: SceneEntityCfg = SceneEntityCfg("robot"),
) -> None:
    """Reset the rover either at the default spawn or at configurable track locations.

    ``start_mode``:
      - ``"spawn"`` (default): uses ``pose_range`` around the track's spawn origin.
      - ``"uniform"``: samples uniformly around the closed track centerline.
      - ``"lap_fractions"``: samples from ``start_positions`` in ``[0, 1)`` around the loop.
      - ``"goals"``: samples from 1-based goal indices in ``start_positions`` (W-course).
    """
    if start_mode == "spawn" and not start_positions:
        envs_mdp.reset_root_state_uniform(
            env, env_ids, pose_range=pose_range, velocity_range=velocity_range or {}, asset_cfg=asset_cfg
        )
        return

    if env_ids is None or isinstance(env_ids, slice):
        ids = torch.arange(env.num_envs, device=env.device, dtype=torch.long)
    else:
        ids = env_ids.to(device=env.device, dtype=torch.long)
    n = int(ids.numel())
    if n == 0:
        return

    goal_cache = _ensure_goal_cache(env)
    mode = start_mode
    if mode == "spawn" and start_positions:
        if goal_cache is not None and all(float(v) >= 1.0 and float(v).is_integer() for v in start_positions):
            mode = "goals"
        else:
            mode = "lap_fractions"

    env_pts, env_tang, _ = _ensure_track_cache(env)
    p_count = env_pts.shape[1]

    if mode == "uniform":
        p_idx = torch.randint(0, p_count, (n,), device=env.device)
        xy = env_pts[ids, p_idx]
        tang = env_tang[ids, p_idx]
    elif mode == "goals":
        if goal_cache is None:
            raise ValueError("start_mode='goals' requires a track with goal gates")
        g_pts, g_nrm, _ = goal_cache
        g_count = g_pts.shape[1]
        vals = [int(round(float(v))) for v in (start_positions or [1])]
        choices = torch.tensor([(v - 1) % g_count for v in vals], device=env.device, dtype=torch.long)
        pick = choices[torch.randint(0, len(choices), (n,), device=env.device)]
        tang = g_nrm[ids, pick]
        xy = g_pts[ids, pick] - 0.15 * tang
    elif mode == "lap_fractions":
        vals = [float(v) % 1.0 for v in (start_positions or [0.0])]
        choices = torch.tensor([int(round(v * p_count)) % p_count for v in vals], device=env.device, dtype=torch.long)
        pick = choices[torch.randint(0, len(choices), (n,), device=env.device)]
        xy = env_pts[ids, pick]
        tang = env_tang[ids, pick]
    else:
        raise ValueError(f"unknown start_mode {start_mode!r}")

    xy = xy + (torch.rand((n, 2), device=env.device) * 2.0 - 1.0) * float(start_jitter_xy)
    yaw = torch.atan2(tang[:, 1], tang[:, 0]) + (torch.rand((n,), device=env.device) * 2.0 - 1.0) * float(start_jitter_yaw)
    robot: Entity = env.scene[asset_cfg.name]
    z = env.scene.env_origins[ids, 2] + robot.data.default_root_state[ids, 2]
    half = 0.5 * yaw
    pos = torch.stack([xy[:, 0], xy[:, 1], z], dim=-1)
    quat = torch.stack([torch.cos(half), torch.zeros_like(half), torch.zeros_like(half), torch.sin(half)], dim=-1)
    robot.write_root_link_pose_to_sim(torch.cat([pos, quat], dim=-1), env_ids=ids)
    robot.write_root_link_velocity_to_sim(torch.zeros((n, 6), device=env.device), env_ids=ids)


__all__ = [
    "LIDAR_ANGLES_DEG",
    "Lidar2DPatternCfg",
    "SharedDriveAction",
    "SharedDriveActionCfg",
    "SharedSteerAction",
    "SharedSteerActionCfg",
    "_ensure_goal_cache",
    "_ensure_track_cache",
    "_nearest_centerline",
    "car_sideslip",
    "car_speed",
    "car_yaw_rate",
    "centerline_offset_l2",
    "curb_contact",
    "goal_reached",
    "goal_time_cost",
    "goals_crossed",
    "lidar_scan",
    "reset_car_on_track",
    "stall_timeout",
    "track_boundary_crash",
    "track_heading_alignment",
    "track_progress_vel",
    "wall_clearance_penalty",
]
