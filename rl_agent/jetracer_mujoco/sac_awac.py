"""PyTorch SAC + AWAC (Advantage-Weighted Actor-Critic) for JetRacer (MuJoCo).

Faithful port of ``rl_agent/awac_sac_agent.py``:
- Squashed Gaussian actor (``tanh`` over ``[-1, 1]``) with twin Q-critics,
  Polyak target critics, and auto-tuned entropy temperature ``alpha``.
- When ``awac_lambda > 0`` and a protected demo buffer is present, adds the
  TD3+BC-style advantage-weighted MSE term on expert batches:
      A(s_d, a_d) = clip(Q_min(s_d, a_d) - Q_min(s_d, a_pi), -10, 10)
      w = stop_grad(min(exp(A / beta), awac_weight_clip))
      L_actor = L_SAC + lambda(t) * mean(w * ||a_pi - clip(a_d, -1, 1)||^2)
- Includes ``EmpiricalNormalization`` inside the exported ONNX graph and a
  ``SacInferenceRunner`` matching ``OnPolicyRunner`` so ``export.py``,
  ``evaluate.py``, and ``render_progress.py`` work without special cases.
"""
from __future__ import annotations

import copy
import math
import os
from pathlib import Path

import torch
import torch.nn as nn
import torch.nn.functional as F

ACTIVATIONS = {
    "elu": nn.ELU,
    "relu": nn.ReLU,
    "selu": nn.SELU,
    "tanh": nn.Tanh,
    "gelu": nn.GELU,
    "silu": nn.SiLU,
    "mish": nn.Mish,
}


def _make_mlp(in_dim: int, hidden_dims: tuple[int, ...], out_dim: int, activation: str) -> nn.Sequential:
    act_cls = ACTIVATIONS.get(activation.lower(), nn.ELU)
    layers: list[nn.Module] = []
    d = in_dim
    for h in hidden_dims:
        layers.append(nn.Linear(d, int(h)))
        layers.append(act_cls())
        d = int(h)
    layers.append(nn.Linear(d, out_dim))
    return nn.Sequential(*layers)


class EmpiricalNormalization(nn.Module):
    """Running mean/std observation normalizer (exportable in ONNX)."""

    def __init__(self, shape: int, eps: float = 1e-2):
        super().__init__()
        self.eps = eps
        self.register_buffer("_mean", torch.zeros(shape, dtype=torch.float32))
        self.register_buffer("_var", torch.ones(shape, dtype=torch.float32))
        self.register_buffer("_std", torch.ones(shape, dtype=torch.float32))
        self.register_buffer("count", torch.tensor(0, dtype=torch.long))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return (x - self._mean) / (self._std + self.eps)

    @torch.no_grad()
    def update(self, x: torch.Tensor) -> None:
        if x.numel() == 0:
            return
        batch_mean = x.mean(dim=0)
        batch_var = x.var(dim=0, unbiased=False) if x.shape[0] > 1 else torch.zeros_like(batch_mean)
        batch_count = x.shape[0]
        total = self.count + batch_count
        delta = batch_mean - self._mean
        new_mean = self._mean + delta * (batch_count / total.clamp(min=1))
        m_a = self._var * self.count
        m_b = batch_var * batch_count
        m2 = m_a + m_b + delta.square() * (self.count * batch_count / total.clamp(min=1))
        self._mean.copy_(new_mean)
        self._var.copy_(m2 / total.clamp(min=1))
        self._std.copy_(torch.sqrt(self._var.clamp(min=1e-6)))
        self.count.copy_(total)


class SquashedGaussianActor(nn.Module):
    LOG_STD_MIN = -20.0
    LOG_STD_MAX = 2.0

    def __init__(self, obs_dim: int, act_dim: int, hidden_dims=(256, 128, 64), activation: str = "elu"):
        super().__init__()
        self.net = _make_mlp(obs_dim, tuple(hidden_dims), act_dim * 2, activation)
        self.act_dim = act_dim

    def forward_stats(self, obs: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        out = self.net(obs)
        mean, log_std = torch.split(out, self.act_dim, dim=-1)
        log_std = torch.clamp(log_std, self.LOG_STD_MIN, self.LOG_STD_MAX)
        return mean, log_std.exp()

    def sample_with_log_prob(self, obs: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        mean, std = self.forward_stats(obs)
        dist = torch.distributions.Normal(mean, std)
        u = dist.rsample()
        a = torch.tanh(u)
        log_prob = dist.log_prob(u) - torch.log((1.0 - a.square()).clamp(min=1e-6))
        return a, log_prob.sum(dim=-1)

    def act_inference(self, obs: torch.Tensor) -> torch.Tensor:
        mean, _ = self.forward_stats(obs)
        return torch.tanh(mean)


class TwinQCritic(nn.Module):
    def __init__(self, obs_dim: int, act_dim: int, hidden_dims=(256, 128, 64), activation: str = "elu"):
        super().__init__()
        self.q1 = _make_mlp(obs_dim + act_dim, tuple(hidden_dims), 1, activation)
        self.q2 = _make_mlp(obs_dim + act_dim, tuple(hidden_dims), 1, activation)

    def forward(self, obs: torch.Tensor, act: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        x = torch.cat([obs, act], dim=-1)
        return self.q1(x).squeeze(-1), self.q2(x).squeeze(-1)


class _OnnxExportPolicy(nn.Module):
    """Wraps obs normalizer + deterministic squashed actor for ONNX export."""

    def __init__(self, obs_norm: EmpiricalNormalization, actor: SquashedGaussianActor):
        super().__init__()
        self.obs_norm = obs_norm
        self.actor = actor

    def forward(self, obs: torch.Tensor) -> torch.Tensor:
        return self.actor.act_inference(self.obs_norm(obs))


class AwacSacAgent:
    """Twin-Q SAC with TD3+BC-style AWAC regularization on a capped demo stream."""

    def __init__(
        self,
        obs_dim: int,
        act_dim: int,
        device: str | torch.device,
        *,
        actor_hidden_dims=(256, 128, 64),
        critic_hidden_dims=(256, 128, 64),
        activation: str = "elu",
        actor_lr: float = 3e-4,
        critic_lr: float = 3e-4,
        alpha_lr: float = 3e-4,
        initial_alpha: float = 0.2,
        gamma: float = 0.99,
        tau: float = 0.005,
        awac_lambda: float = 0.0,
        awac_beta: float = 1.0,
        awac_weight_clip: float = 20.0,
        awac_lambda_decay_steps: int = 0,
        awac_lambda_min: float = 0.0,
    ):
        self.obs_dim = int(obs_dim)
        self.act_dim = int(act_dim)
        self.device = torch.device(device)
        self.gamma = float(gamma)
        self.tau = float(tau)
        self.awac_lambda = float(awac_lambda)
        self.awac_beta = max(1e-4, float(awac_beta))
        self.awac_weight_clip = float(awac_weight_clip)
        self.awac_lambda_decay_steps = int(awac_lambda_decay_steps)
        self.awac_lambda_min = float(awac_lambda_min)

        self.actor_hidden_dims = tuple(actor_hidden_dims)
        self.critic_hidden_dims = tuple(critic_hidden_dims)
        self.activation = str(activation)

        self.obs_norm = EmpiricalNormalization(self.obs_dim).to(self.device)
        self.actor = SquashedGaussianActor(
            self.obs_dim, self.act_dim, self.actor_hidden_dims, self.activation
        ).to(self.device)
        self.critic = TwinQCritic(
            self.obs_dim, self.act_dim, self.critic_hidden_dims, self.activation
        ).to(self.device)
        self.critic_target = copy.deepcopy(self.critic).to(self.device)
        for p in self.critic_target.parameters():
            p.requires_grad_(False)

        self.log_alpha = torch.tensor(
            [math.log(max(float(initial_alpha), 1e-6))],
            dtype=torch.float32,
            device=self.device,
            requires_grad=True,
        )
        self.target_entropy = -float(self.act_dim)

        self.actor_opt = torch.optim.Adam(self.actor.parameters(), lr=float(actor_lr))
        self.critic_opt = torch.optim.Adam(self.critic.parameters(), lr=float(critic_lr))
        self.alpha_opt = torch.optim.Adam([self.log_alpha], lr=float(alpha_lr))
        self.train_steps = 0

    @property
    def alpha(self) -> torch.Tensor:
        return self.log_alpha.exp()

    def current_lambda(self) -> float:
        if self.awac_lambda <= 0.0:
            return 0.0
        if self.awac_lambda_decay_steps <= 0:
            return self.awac_lambda
        frac = min(1.0, self.train_steps / float(self.awac_lambda_decay_steps))
        return self.awac_lambda + frac * (self.awac_lambda_min - self.awac_lambda)

    @torch.no_grad()
    def act(self, obs: torch.Tensor, deterministic: bool = False) -> torch.Tensor:
        nobs = self.obs_norm(obs)
        if deterministic:
            return self.actor.act_inference(nobs)
        a, _ = self.actor.sample_with_log_prob(nobs)
        return a

    def bc_step(self, demo_batch: dict[str, torch.Tensor]) -> float:
        s = self.obs_norm(demo_batch["obs"])
        a_target = torch.clamp(demo_batch["act"], -1.0, 1.0)
        a_pred = self.actor.act_inference(s)
        loss = F.mse_loss(a_pred, a_target)
        self.actor_opt.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(self.actor.parameters(), 1.0)
        self.actor_opt.step()
        return float(loss.item())

    def update(self, rl_batch: dict[str, torch.Tensor], demo_batch: dict[str, torch.Tensor] | None = None,
               *, update_actor: bool = True) -> dict[str, float]:
        s = self.obs_norm(rl_batch["obs"])
        a = torch.clamp(rl_batch["act"], -1.0, 1.0)
        r = rl_batch["rew"]
        ns = self.obs_norm(rl_batch["next_obs"])
        d = rl_batch["done"]

        with torch.no_grad():
            na, next_log_pi = self.actor.sample_with_log_prob(ns)
            tq1, tq2 = self.critic_target(ns, na)
            tq_min = torch.minimum(tq1, tq2) - self.alpha.detach() * next_log_pi
            target_q = r + self.gamma * (1.0 - d) * tq_min

        q1, q2 = self.critic(s, a)
        critic_loss = F.mse_loss(q1, target_q) + F.mse_loss(q2, target_q)
        self.critic_opt.zero_grad()
        critic_loss.backward()
        nn.utils.clip_grad_norm_(self.critic.parameters(), 1.0)
        self.critic_opt.step()

        metrics = {"critic_loss": float(critic_loss.item()), "actor_loss": 0.0, "awac_bc_loss": 0.0,
                   "alpha": float(self.alpha.item()), "awac_lambda": self.current_lambda()}

        if update_actor:
            for p in self.critic.parameters():
                p.requires_grad_(False)
            a_new, log_pi = self.actor.sample_with_log_prob(s)
            q1_pi, q2_pi = self.critic(s, a_new)
            sac_actor_loss = (self.alpha.detach() * log_pi - torch.minimum(q1_pi, q2_pi)).mean()
            total_actor_loss = sac_actor_loss

            lam = self.current_lambda()
            if demo_batch is not None and lam > 0.0:
                sd = self.obs_norm(demo_batch["obs"])
                ad = torch.clamp(demo_batch["act"], -1.0, 1.0)
                a_pi_d, _ = self.actor.sample_with_log_prob(sd)
                with torch.no_grad():
                    q_demo = torch.minimum(*self.critic(sd, ad))
                    v_s = torch.minimum(*self.critic(sd, a_pi_d))
                    adv = torch.clamp(q_demo - v_s, -10.0, 10.0)
                    w = torch.clamp(torch.exp(adv / self.awac_beta), max=self.awac_weight_clip)
                bc_se = torch.sum((a_pi_d - ad).square(), dim=-1)
                awac_bc = (w * bc_se).mean()
                total_actor_loss = sac_actor_loss + lam * awac_bc
                metrics["awac_bc_loss"] = float(awac_bc.item())

            self.actor_opt.zero_grad()
            total_actor_loss.backward()
            nn.utils.clip_grad_norm_(self.actor.parameters(), 1.0)
            self.actor_opt.step()
            for p in self.critic.parameters():
                p.requires_grad_(True)

            alpha_loss = -(self.log_alpha * (log_pi + self.target_entropy).detach()).mean()
            self.alpha_opt.zero_grad()
            alpha_loss.backward()
            self.alpha_opt.step()

            metrics["actor_loss"] = float(total_actor_loss.item())
            metrics["alpha"] = float(self.alpha.item())

        with torch.no_grad():
            for p, tp in zip(self.critic.parameters(), self.critic_target.parameters()):
                tp.data.mul_(1.0 - self.tau).add_(self.tau * p.data)

        self.train_steps += 1
        return metrics

    def state_dict(self) -> dict:
        return {
            "algo": "awac_sac",
            "obs_dim": self.obs_dim,
            "act_dim": self.act_dim,
            "actor_hidden_dims": self.actor_hidden_dims,
            "critic_hidden_dims": self.critic_hidden_dims,
            "activation": self.activation,
            "obs_norm_state_dict": self.obs_norm.state_dict(),
            "actor_state_dict": self.actor.state_dict(),
            "critic_state_dict": self.critic.state_dict(),
            "critic_target_state_dict": self.critic_target.state_dict(),
            "log_alpha": self.log_alpha.detach().cpu(),
            "actor_opt": self.actor_opt.state_dict(),
            "critic_opt": self.critic_opt.state_dict(),
            "alpha_opt": self.alpha_opt.state_dict(),
            "train_steps": self.train_steps,
        }

    def load_state_dict(self, state: dict) -> None:
        self.obs_norm.load_state_dict(state["obs_norm_state_dict"])
        self.actor.load_state_dict(state["actor_state_dict"])
        if "critic_state_dict" in state:
            self.critic.load_state_dict(state["critic_state_dict"])
        if "critic_target_state_dict" in state:
            self.critic_target.load_state_dict(state["critic_target_state_dict"])
        if "log_alpha" in state:
            with torch.no_grad():
                self.log_alpha.copy_(state["log_alpha"].to(self.device))
        if "actor_opt" in state:
            self.actor_opt.load_state_dict(state["actor_opt"])
        if "critic_opt" in state:
            self.critic_opt.load_state_dict(state["critic_opt"])
        if "alpha_opt" in state:
            self.alpha_opt.load_state_dict(state["alpha_opt"])
        self.train_steps = int(state.get("train_steps", 0))

    def save(self, path: str | Path) -> None:
        torch.save(self.state_dict(), str(path))

    def export_onnx(self, path: str | Path) -> None:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        model = _OnnxExportPolicy(
            copy.deepcopy(self.obs_norm).cpu().eval(),
            copy.deepcopy(self.actor).cpu().eval(),
        )
        dummy = torch.zeros((1, self.obs_dim), dtype=torch.float32)
        torch.onnx.export(
            model,
            dummy,
            str(out),
            input_names=["obs"],
            output_names=["actions"],
            dynamic_axes={"obs": {0: "batch"}, "actions": {0: "batch"}},
            opset_version=17,
        )


def is_sac_checkpoint(checkpoint_path: str | Path) -> bool:
    ckpt = torch.load(str(checkpoint_path), map_location="cpu", weights_only=False)
    return isinstance(ckpt, dict) and ckpt.get("algo") == "awac_sac"


class SacInferenceRunner:
    """Drop-in ``OnPolicyRunner`` adapter for ``export.py``, ``evaluate.py`` and ``render_progress.py``."""

    def __init__(self, env=None, agent_cfg=None, device="cpu"):
        del env, agent_cfg
        self.device = torch.device(device)
        self.agent: AwacSacAgent | None = None

    def load(self, checkpoint_path: str, map_location=None) -> None:
        dev = map_location or self.device
        state = torch.load(str(checkpoint_path), map_location=dev, weights_only=False)
        self.agent = AwacSacAgent(
            state["obs_dim"],
            state["act_dim"],
            dev,
            actor_hidden_dims=tuple(state.get("actor_hidden_dims", (256, 128, 64))),
            critic_hidden_dims=tuple(state.get("critic_hidden_dims", (256, 128, 64))),
            activation=state.get("activation", "elu"),
        )
        self.agent.load_state_dict(state)
        self.agent.actor.eval()
        self.agent.obs_norm.eval()

    def get_inference_policy(self, device=None):
        assert self.agent is not None
        dev = torch.device(device or self.device)
        self.agent.obs_norm.to(dev)
        self.agent.actor.to(dev)

        def _policy(obs) -> torch.Tensor:
            if not isinstance(obs, torch.Tensor) and hasattr(obs, "__getitem__"):
                obs = obs["actor"]
            with torch.inference_mode():
                return self.agent.act(obs.to(dev), deterministic=True)

        return _policy

    def export_policy_to_onnx(self, path: str, filename: str = "policy.onnx") -> None:
        assert self.agent is not None
        self.agent.export_onnx(Path(path) / filename)


def mlp_hidden_dims(state_dict: dict) -> tuple[int, ...] | None:
    """Hidden widths of an ``mlp.<i>.weight`` Sequential, from its saved weights."""
    layers = sorted(
        (int(k.split(".")[1]), v) for k, v in state_dict.items()
        if k.startswith("mlp.") and k.endswith(".weight") and k.split(".")[1].isdigit()
    )
    if len(layers) < 2:
        return None
    return tuple(int(w.shape[0]) for _, w in layers[:-1])


def _teacher_rl_cfg(task_id: str, checkpoint: str | Path):
    """The task's own rsl_rl cfg, sized to the checkpoint's networks.

    In a TRAIN job ``load_rl_cfg`` is wrapped by ``cfg_hook.apply_agent``, which
    writes the *student's* experiment design (hidden dims, activation) into the
    cfg. A teacher checkpoint was trained with its own, so read the cfg with
    that hook off and take the layer widths from the saved weights.
    """
    from mjlab.tasks.registry import load_rl_cfg

    saved = os.environ.pop("MJLAB_EXPERIMENT_DESIGN", None)
    try:
        agent_cfg = load_rl_cfg(task_id)
    finally:
        if saved is not None:
            os.environ["MJLAB_EXPERIMENT_DESIGN"] = saved
    ckpt = torch.load(str(checkpoint), map_location="cpu", weights_only=False)
    for part in ("actor", "critic"):
        dims = mlp_hidden_dims(ckpt.get(f"{part}_state_dict") or {}) if isinstance(ckpt, dict) else None
        sub = getattr(agent_cfg, part, None)
        if dims and sub is not None and hasattr(sub, "hidden_dims"):
            sub.hidden_dims = dims
    return agent_cfg


def load_policy_for_inference(task_id: str, env, checkpoint: str | Path, device: str = "cpu"):
    """Load either an AWAC-SAC or an rsl_rl PPO inference policy for ``checkpoint``."""
    from dataclasses import asdict
    from mjlab.tasks.registry import load_runner_cls
    from rsl_rl.runners import OnPolicyRunner

    if is_sac_checkpoint(checkpoint):
        runner = SacInferenceRunner(env, device=device)
        runner.load(str(checkpoint), map_location=device)
        return runner.get_inference_policy(device=device)
    agent_cfg = _teacher_rl_cfg(task_id, checkpoint)
    runner_cls = load_runner_cls(task_id) or OnPolicyRunner
    runner = runner_cls(env, asdict(agent_cfg), device=device)
    runner.load(str(checkpoint), map_location=device)
    return runner.get_inference_policy(device=device)
