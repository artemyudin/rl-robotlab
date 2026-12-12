"""PyTorch GPU two-table replay buffer with protected capped expert demos.

Port of ``rl_agent/replay.py``:
- **Single-table mode** (``demo_capacity == 0``): demos prefill the online FIFO
  table and are gradually evicted as online experience arrives.
- **Two-table mode** (``demo_capacity > 0``, i.e. ``demo_min_keep > 0``):
  online transitions go into ``online`` (FIFO eviction), while up to
  ``demo_capacity`` expert transitions live in a separate ``demo`` table that
  never receives online writes, keeping them protected for AWAC and mixed
  ``demo_sample_ratio`` sampling.
"""
from __future__ import annotations

import torch


class ReplayTable:
    """Pre-allocated ring buffer on ``device`` with uniform O(1) sampling."""

    def __init__(self, capacity: int, obs_dim: int, act_dim: int, device: str | torch.device):
        self.capacity = max(1, int(capacity))
        self.obs_dim = int(obs_dim)
        self.act_dim = int(act_dim)
        self.device = torch.device(device)
        self.obs = torch.zeros((self.capacity, self.obs_dim), dtype=torch.float32, device=self.device)
        self.act = torch.zeros((self.capacity, self.act_dim), dtype=torch.float32, device=self.device)
        self.rew = torch.zeros((self.capacity,), dtype=torch.float32, device=self.device)
        self.next_obs = torch.zeros((self.capacity, self.obs_dim), dtype=torch.float32, device=self.device)
        self.done = torch.zeros((self.capacity,), dtype=torch.float32, device=self.device)
        self._ptr = 0
        self._size = 0

    @property
    def size(self) -> int:
        return self._size

    def add_batch(self, obs, act, rew, next_obs, done) -> int:
        obs_t = torch.as_tensor(obs, dtype=torch.float32, device=self.device)
        act_t = torch.as_tensor(act, dtype=torch.float32, device=self.device)
        rew_t = torch.as_tensor(rew, dtype=torch.float32, device=self.device).reshape(-1)
        nxt_t = torch.as_tensor(next_obs, dtype=torch.float32, device=self.device)
        done_t = torch.as_tensor(done, dtype=torch.float32, device=self.device).reshape(-1)
        n = int(obs_t.shape[0])
        if n == 0:
            return 0
        if n >= self.capacity:
            obs_t = obs_t[-self.capacity:]
            act_t = act_t[-self.capacity:]
            rew_t = rew_t[-self.capacity:]
            nxt_t = nxt_t[-self.capacity:]
            done_t = done_t[-self.capacity:]
            n = self.capacity
        end = self._ptr + n
        if end <= self.capacity:
            sl = slice(self._ptr, end)
            self.obs[sl] = obs_t
            self.act[sl] = act_t
            self.rew[sl] = rew_t
            self.next_obs[sl] = nxt_t
            self.done[sl] = done_t
        else:
            first = self.capacity - self._ptr
            rest = n - first
            self.obs[self._ptr:] = obs_t[:first]
            self.act[self._ptr:] = act_t[:first]
            self.rew[self._ptr:] = rew_t[:first]
            self.next_obs[self._ptr:] = nxt_t[:first]
            self.done[self._ptr:] = done_t[:first]
            self.obs[:rest] = obs_t[first:]
            self.act[:rest] = act_t[first:]
            self.rew[:rest] = rew_t[first:]
            self.next_obs[:rest] = nxt_t[first:]
            self.done[:rest] = done_t[first:]
        self._ptr = end % self.capacity
        self._size = min(self.capacity, self._size + n)
        return n

    def sample(self, batch_size: int) -> dict[str, torch.Tensor]:
        if self._size <= 0:
            raise RuntimeError("cannot sample from an empty ReplayTable")
        idx = torch.randint(0, self._size, (int(batch_size),), device=self.device)
        return {
            "obs": self.obs[idx],
            "act": self.act[idx],
            "rew": self.rew[idx],
            "next_obs": self.next_obs[idx],
            "done": self.done[idx],
        }

    def state_dict(self) -> dict:
        return {
            "obs": self.obs[:self._size].cpu(),
            "act": self.act[:self._size].cpu(),
            "rew": self.rew[:self._size].cpu(),
            "next_obs": self.next_obs[:self._size].cpu(),
            "done": self.done[:self._size].cpu(),
            "ptr": self._ptr,
            "size": self._size,
        }

    def load_state_dict(self, state: dict) -> None:
        sz = min(self.capacity, int(state["size"]))
        self.obs[:sz] = state["obs"][:sz].to(self.device)
        self.act[:sz] = state["act"][:sz].to(self.device)
        self.rew[:sz] = state["rew"][:sz].to(self.device)
        self.next_obs[:sz] = state["next_obs"][:sz].to(self.device)
        self.done[:sz] = state["done"][:sz].to(self.device)
        self._size = sz
        self._ptr = int(state["ptr"]) % self.capacity


class TwoTableReplayBuffer:
    """Online FIFO table + optional protected expert demo table."""

    def __init__(
        self,
        online_capacity: int,
        obs_dim: int,
        act_dim: int,
        device: str | torch.device,
        *,
        demo_capacity: int = 0,
        demo_sample_ratio: float = 0.0,
    ):
        self.online = ReplayTable(online_capacity, obs_dim, act_dim, device)
        self.demo_capacity = max(0, int(demo_capacity))
        self.demo = ReplayTable(self.demo_capacity, obs_dim, act_dim, device) if self.demo_capacity > 0 else None
        self.demo_sample_ratio = max(0.0, min(1.0, float(demo_sample_ratio)))

    def prefill_demos(self, batch: dict, max_prefill: int) -> int:
        """Load expert transitions up to ``max_prefill`` (and ``demo_capacity`` in two-table mode)."""
        n_avail = int(len(batch["obs"]))
        cap = n_avail if max_prefill <= 0 else min(n_avail, int(max_prefill))
        if self.demo is not None:
            cap = min(cap, self.demo.capacity)
            return self.demo.add_batch(
                batch["obs"][:cap],
                batch["act"][:cap],
                batch["rew"][:cap],
                batch["next_obs"][:cap],
                batch["done"][:cap],
            )
        return self.online.add_batch(
            batch["obs"][:cap],
            batch["act"][:cap],
            batch["rew"][:cap],
            batch["next_obs"][:cap],
            batch["done"][:cap],
        )

    def add_online(self, obs, act, rew, next_obs, done) -> int:
        return self.online.add_batch(obs, act, rew, next_obs, done)

    def sample_rl_batch(self, batch_size: int) -> dict[str, torch.Tensor]:
        bs = int(batch_size)
        if self.demo is None or self.demo.size <= 0 or self.demo_sample_ratio <= 0.0:
            return self.online.sample(bs)
        if self.demo_sample_ratio >= 1.0 or self.online.size <= 0:
            return self.demo.sample(bs)
        n_demo = max(1, min(bs - 1, int(round(bs * self.demo_sample_ratio))))
        n_online = bs - n_demo
        d_b = self.demo.sample(n_demo)
        o_b = self.online.sample(n_online)
        return {k: torch.cat([d_b[k], o_b[k]], dim=0) for k in d_b}

    def sample_demo_batch(self, batch_size: int) -> dict[str, torch.Tensor] | None:
        if self.demo is None or self.demo.size <= 0:
            return None
        return self.demo.sample(batch_size)
