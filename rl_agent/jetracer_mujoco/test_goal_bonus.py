"""Goal-count v4 bonus scale and the W-course stall timeout."""
import pathlib
import sys

import torch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import math  # noqa: E402

from jetracer.tasks.mdp import curb_contact, stall_timeout, track_boundary_crash  # noqa: E402
from jetracer.tasks.rewards import goal_cross_bonus, goal_reached, goals_crossed  # noqa: E402


def test_goal_cross_bonus_matches_unity_v4():
    crossed = torch.tensor([True, True, True, False])
    steps = torch.tensor([1.0, 100.0, 200.0, 10.0])
    # quickness_ref 0 keeps the historical 1-on-cross.
    assert torch.equal(goal_cross_bonus(crossed, steps, 0.0), torch.tensor([1.0, 1.0, 1.0, 0.0]))
    # Unity: 0.5 + 0.5 * max(0, 1 - steps/100). steps 1 -> 0.995, 100 -> 0.5, 200 -> 0.5.
    scaled = goal_cross_bonus(crossed, steps, 100.0)
    expect = torch.tensor([0.995, 0.5, 0.5, 0.0])
    assert torch.allclose(scaled, expect)


class _Robot:
    def __init__(self, speed):
        self.data = type("D", (), {})()
        self.data.root_link_lin_vel_b = torch.tensor([[speed, 0.0, 0.0]])


class _Env:
    def __init__(self):
        self.num_envs = 1
        self.device = "cpu"
        self.step_dt = 0.02
        self.episode_length_buf = torch.tensor([0])
        self.scene = {"robot": _Robot(0.0)}


def test_stall_timeout_fires_after_one_second_and_clears_when_moving():
    env = _Env()
    # Reset step clears the counter.
    assert not bool(stall_timeout(env, speed_mps=0.15, hold_s=0.04).item())
    env.episode_length_buf = torch.tensor([1])
    assert not bool(stall_timeout(env, speed_mps=0.15, hold_s=0.04).item())
    env.episode_length_buf = torch.tensor([2])
    assert bool(stall_timeout(env, speed_mps=0.15, hold_s=0.04).item())
    env.scene["robot"].data.root_link_lin_vel_b[0, 0] = 1.0
    env.episode_length_buf = torch.tensor([3])
    assert not bool(stall_timeout(env, speed_mps=0.15, hold_s=0.04).item())
    env.scene["robot"].data.root_link_lin_vel_b[0, 0] = 0.0
    env.episode_length_buf = torch.tensor([0])
    assert not bool(stall_timeout(env, speed_mps=0.15, hold_s=0.04).item())


class _PoseRobot:
    def __init__(self, xy_yaw):
        self.data = type("D", (), {})()
        pos, quat = [], []
        for x, y, yaw in xy_yaw:
            pos.append([x, y, 0.034])
            quat.append([math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2)])
        self.data.root_link_pos_w = torch.tensor(pos)
        self.data.root_link_quat_w = torch.tensor(quat)


def test_curb_contact_catches_wheels_before_track_boundary():
    # Straight centreline along +x, road half-width 0.40 m (curb face at y=0.40).
    poses = [
        (0.0, 0.29, 0.0),  # parallel, wheel face at 0.386: clear
        (0.0, 0.30, 0.0),  # parallel, wheel face at 0.396: touching
        (0.0, 0.25, math.radians(30)),  # nose corner at ~0.44: into the curb
        (0.0, -0.30, 0.0),  # right-hand curb
    ]
    env = type("E", (), {})()
    env.num_envs = len(poses)
    env.device = "cpu"
    env.scene = {"robot": _PoseRobot(poses)}
    xs = torch.arange(-2.0, 2.0001, 0.02)
    pts = torch.stack((xs, torch.zeros_like(xs)), dim=-1)
    tang = torch.tensor([1.0, 0.0]).expand_as(pts)
    env._jetracer_track_cache = (
        pts.expand(len(poses), -1, -1),
        tang.expand(len(poses), -1, -1),
        torch.full((len(poses),), 0.40),
    )
    hit = curb_contact(env, pad_m=0.005)
    assert hit.tolist() == [False, True, True, True]
    # The rear-axle centre check misses the angled approach.
    assert not bool(track_boundary_crash(env, car_margin_m=0.10)[2])


def _gate_env(x):
    """One car on a straight with gates at x=1 and x=3 (travel +x)."""
    env = type("E", (), {})()
    env.num_envs = 1
    env.device = "cpu"
    env.common_step_counter = 0
    env.episode_length_buf = torch.tensor([5])
    env.scene = {"robot": _PoseRobot([(x, 0.0, 0.0)])}
    pts = torch.tensor([[[1.0, 0.0], [3.0, 0.0]]])
    nrm = torch.tensor([[[1.0, 0.0], [1.0, 0.0]]])
    env._jetracer_goal_cache = (pts, nrm, torch.tensor([[0.5, 0.5]]))
    env._jetracer_next_goal = torch.tensor([0])
    env._jetracer_goals_reached = torch.zeros(1)
    env._jetracer_prev_goal_signed = torch.tensor([x - 1.0])
    env._jetracer_steps_since_goal = torch.zeros(1)
    env._jetracer_prev_ep_len = torch.tensor([4])
    return env


def _move(env, x):
    env.common_step_counter += 1
    env.episode_length_buf = env.episode_length_buf + 1
    env.scene["robot"].data.root_link_pos_w[0, 0] = x


def test_goals_metric_counts_each_crossing_once_alongside_reward():
    env = _gate_env(0.8)
    _move(env, 1.2)  # crosses gate 1
    # Reward term and metric term in the same env step share one gate update.
    assert goal_reached(env).tolist() == [1.0]
    assert goals_crossed(env).tolist() == [1.0]
    assert env._jetracer_goals_reached.tolist() == [1.0]
    assert env._jetracer_next_goal.tolist() == [1]
    _move(env, 1.5)  # no crossing
    assert goals_crossed(env).tolist() == [0.0]
    assert goal_reached(env).tolist() == [0.0]
    _move(env, 3.1)  # crosses gate 2; metric alone (reward term dropped by a design)
    assert goals_crossed(env).tolist() == [1.0]
    assert env._jetracer_goals_reached.tolist() == [2.0]


def test_teacher_hidden_dims_from_checkpoint_weights():
    from jetracer_mujoco.sac_awac import mlp_hidden_dims

    # rsl_rl MLP: Linear at even indices, activations between (256-128-64 -> 2).
    sd = {
        "mlp.0.weight": torch.zeros(256, 31), "mlp.0.bias": torch.zeros(256),
        "mlp.2.weight": torch.zeros(128, 256), "mlp.2.bias": torch.zeros(128),
        "mlp.4.weight": torch.zeros(64, 128), "mlp.4.bias": torch.zeros(64),
        "mlp.6.weight": torch.zeros(2, 64), "mlp.6.bias": torch.zeros(2),
        "std": torch.zeros(2),
    }
    assert mlp_hidden_dims(sd) == (256, 128, 64)
    assert mlp_hidden_dims({"std": torch.zeros(2)}) is None


def test_goals_metric_zero_without_gates(monkeypatch):
    from jetracer.tasks import rewards

    env = type("E", (), {})()
    env.num_envs = 2
    env.device = "cpu"
    # Tracks without gates (oval, home): no goal cache.
    monkeypatch.setattr(rewards, "_ensure_goal_cache", lambda _env: None)
    assert goals_crossed(env).tolist() == [0.0, 0.0]
    assert goal_reached(env).tolist() == [0.0, 0.0]
