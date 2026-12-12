"""Unit tests for JetRacer (MuJoCo) AWAC-SAC + capped expert demo replay."""
import pathlib
import sys

import numpy as np
import pytest
import torch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from jetracer_mujoco import demo_loader, experiment_design  # noqa: E402
from jetracer_mujoco.replay import TwoTableReplayBuffer  # noqa: E402
from jetracer_mujoco.sac_awac import (  # noqa: E402
    AwacSacAgent,
    SacInferenceRunner,
    is_sac_checkpoint,
)


def _fake_batch(n, obs_dim=31, act_dim=2, fill=0.0):
    return {
        "obs": np.full((n, obs_dim), fill, dtype=np.float32),
        "act": np.full((n, act_dim), 0.25, dtype=np.float32),
        "rew": np.ones(n, dtype=np.float32),
        "next_obs": np.full((n, obs_dim), fill, dtype=np.float32),
        "done": np.zeros(n, dtype=np.float32),
    }


def test_two_table_demo_cap_survives_online_overwrite():
    buf = TwoTableReplayBuffer(online_capacity=16, obs_dim=31, act_dim=2, device="cpu",
                               demo_capacity=10, demo_sample_ratio=0.5)
    loaded = buf.prefill_demos(_fake_batch(25, fill=7.0), max_prefill=20)
    assert loaded == 10  # capped by demo_capacity (demo_min_keep)
    assert buf.demo.size == 10
    assert buf.online.size == 0

    # Flood online table past capacity; demo table must remain untouched.
    for _ in range(10):
        buf.add_online(np.zeros((8, 31), dtype=np.float32), np.zeros((8, 2), dtype=np.float32),
                       np.zeros(8, dtype=np.float32), np.zeros((8, 31), dtype=np.float32),
                       np.zeros(8, dtype=np.float32))
    assert buf.online.size == 16
    assert buf.demo.size == 10
    demo_b = buf.sample_demo_batch(12)
    assert torch.allclose(demo_b["obs"], torch.full((12, 31), 7.0))

    rl_b = buf.sample_rl_batch(10)
    assert rl_b["obs"].shape == (10, 31)


def test_awac_sac_update_decay_and_onnx_export(tmp_path):
    agent = AwacSacAgent(
        31, 2, "cpu",
        awac_lambda=1.0, awac_beta=1.0, awac_weight_clip=20.0, awac_lambda_decay_steps=4,
    )
    buf = TwoTableReplayBuffer(64, 31, 2, "cpu", demo_capacity=16, demo_sample_ratio=0.0)
    buf.prefill_demos(_fake_batch(16, fill=0.5), max_prefill=16)
    buf.add_online(np.random.randn(32, 31).astype(np.float32),
                   np.random.uniform(-1, 1, (32, 2)).astype(np.float32),
                   np.ones(32, dtype=np.float32),
                   np.random.randn(32, 31).astype(np.float32),
                   np.zeros(32, dtype=np.float32))

    assert agent.current_lambda() == pytest.approx(1.0)
    m = agent.update(buf.sample_rl_batch(16), buf.sample_demo_batch(16))
    assert np.isfinite(m["critic_loss"]) and np.isfinite(m["actor_loss"]) and np.isfinite(m["awac_bc_loss"])
    assert agent.current_lambda() == pytest.approx(0.75)

    for _ in range(3):
        agent.update(buf.sample_rl_batch(16), buf.sample_demo_batch(16))
    assert agent.current_lambda() == pytest.approx(0.0)

    ckpt = tmp_path / "model_0.pt"
    agent.save(ckpt)
    assert is_sac_checkpoint(ckpt)

    runner = SacInferenceRunner(device="cpu")
    runner.load(str(ckpt))
    pol = runner.get_inference_policy(device="cpu")
    out = pol(torch.zeros((2, 31), dtype=torch.float32))
    assert out.shape == (2, 2) and torch.isfinite(out).all()

    onnx_out = tmp_path / "policy_0.onnx"
    runner.export_policy_to_onnx(str(tmp_path), "policy_0.onnx")
    assert onnx_out.is_file() and onnx_out.stat().st_size > 0


def test_adapt_unity_demo_batch_scales_and_flips_steer():
    obs32 = np.zeros((2, 32), dtype=np.float32)
    obs32[:, 0] = 0.5  # dist_from_traj (dropped)
    obs32[:, 1] = 17.6  # speed in Unity units/s -> 1.0 m/s
    obs32[:, 2] = 0.1  # sideslip
    obs32[:, 3:] = 17.6 * 2.0  # 2.0 m in Unity units -> 0.2 normalized
    act = np.array([[0.4, 0.5], [0.8, -0.25]], dtype=np.float32)

    o_mj, a_mj = demo_loader.adapt_unity_demo_batch(obs32, act)
    assert o_mj.shape == (2, 31)
    assert o_mj[0, 0] == pytest.approx(1.0)
    assert o_mj[0, 1] == pytest.approx(0.1)
    assert np.allclose(o_mj[:, 2:], 0.2)
    assert np.allclose(a_mj, [[0.4, -0.5], [0.8, 0.25]])


def test_bootstrap_done_keeps_timeout_only_with_real_next_state():
    dones = torch.tensor([1, 1, 0])
    extras = {"time_outs": torch.tensor([1, 0, 0])}
    kept = demo_loader.bootstrap_done(dones, extras, manual_reset=True)
    assert torch.equal(kept, torch.tensor([0.0, 1.0, 0.0]))
    cut = demo_loader.bootstrap_done(dones, extras, manual_reset=False)
    assert torch.equal(cut, torch.tensor([1.0, 1.0, 0.0]))


def test_reset_done_envs_resets_only_finished():
    class Raw:
        device = "cpu"

        def reset(self, env_ids=None):
            self.ids = env_ids

    raw = Raw()

    class Wrapped:
        unwrapped = raw

    demo_loader.reset_done_envs(Wrapped(), torch.tensor([0, 1, 0, 1]))
    assert torch.equal(raw.ids, torch.tensor([1, 3]))
    demo_loader.reset_done_envs(Wrapped(), torch.zeros(4))
    assert torch.equal(raw.ids, torch.tensor([1, 3]))


def test_experiment_design_validates_awac_fields():
    validated = experiment_design.validate({
        "algorithm": "awac_sac",
        "awac_lambda": 0.5,
        "demo_min_keep": 50000,
        "demo_prefill_count": 50000,
        "demo_sample_ratio": 0.25,
        "bc_pretrain_steps": 5000,
        "demo_checkpoint": "/jetracer_mujoco_rl/logs/rsl_rl/model_999.pt",
    })
    assert validated["algorithm"] == "awac_sac"
    assert validated["demo_min_keep"] == 50000
