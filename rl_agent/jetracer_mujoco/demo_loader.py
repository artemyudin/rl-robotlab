"""Load capped expert demonstrations for JetRacer (MuJoCo) AWAC/SAC training.

Supports:
1. Unity ``.tfrecord`` directories (pure-Python TFRecord + ``tf.train.Example``
   wire parser; no TensorFlow dependency), adapting 32-D ``donut`` (or 31-D
   ``donut_no_hint``) observations and Unity ``+right`` steering to MuJoCo's
   31-D SI contract.
2. Native MuJoCo ``.npz`` / ``.pt`` trajectory files.
3. Live teacher-checkpoint rollouts (collecting native MuJoCo ``(s, a, r, s', done)``
   transitions from a saved PPO or AWAC-SAC checkpoint).
"""
from __future__ import annotations

import pathlib
import struct
from typing import Optional

import numpy as np
import torch

UNITY_WCOURSE_SCALE = 17.6
MUJOCO_LIDAR_MAX_M = 10.0
LAST_STEP_TYPE = 2  # tf_agents.trajectories.time_step.StepType.LAST


def _read_varint(buf: memoryview, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7


def _skip_field(buf: memoryview, pos: int, wire: int) -> int:
    if wire == 0:
        _, pos = _read_varint(buf, pos)
        return pos
    if wire == 1:
        return pos + 8
    if wire == 2:
        n, pos = _read_varint(buf, pos)
        return pos + n
    if wire == 5:
        return pos + 4
    raise ValueError(f"unsupported protobuf wire type {wire}")


def _decode_feature(buf: memoryview) -> tuple[list[float], list[int]]:
    floats: list[float] = []
    ints: list[int] = []
    pos, end = 0, len(buf)
    while pos < end:
        tag, pos = _read_varint(buf, pos)
        field, wire = tag >> 3, tag & 7
        if field == 2 and wire == 2:  # FloatList
            n, pos = _read_varint(buf, pos)
            sub, sub_end = buf[pos:pos + n], n
            pos += n
            sp = 0
            while sp < sub_end:
                ftag, sp = _read_varint(sub, sp)
                ff, fw = ftag >> 3, ftag & 7
                if ff == 1 and fw == 2:  # packed float32
                    fn, sp = _read_varint(sub, sp)
                    floats.extend(np.frombuffer(sub[sp:sp + fn], dtype="<f4").tolist())
                    sp += fn
                elif ff == 1 and fw == 5:  # unpacked float32
                    floats.append(struct.unpack_from("<f", sub, sp)[0])
                    sp += 4
                else:
                    sp = _skip_field(sub, sp, fw)
        elif field == 3 and wire == 2:  # Int64List
            n, pos = _read_varint(buf, pos)
            sub, sub_end = buf[pos:pos + n], n
            pos += n
            sp = 0
            while sp < sub_end:
                itag, sp = _read_varint(sub, sp)
                ifield, iwire = itag >> 3, itag & 7
                if ifield == 1 and iwire == 2:  # packed varint
                    in_len, sp = _read_varint(sub, sp)
                    iend = sp + in_len
                    while sp < iend:
                        v, sp = _read_varint(sub, sp)
                        ints.append(v - (1 << 64) if v >= (1 << 63) else v)
                elif ifield == 1 and iwire == 0:
                    v, sp = _read_varint(sub, sp)
                    ints.append(v - (1 << 64) if v >= (1 << 63) else v)
                else:
                    sp = _skip_field(sub, sp, iwire)
        else:
            pos = _skip_field(buf, pos, wire)
    return floats, ints


def parse_tf_example(raw_bytes: bytes) -> dict[str, tuple[list[float], list[int]]]:
    """Decode a serialized ``tf.train.Example`` into ``{key: (floats, ints)}``."""
    out: dict[str, tuple[list[float], list[int]]] = {}
    mv = memoryview(raw_bytes)
    pos, end = 0, len(mv)
    while pos < end:
        tag, pos = _read_varint(mv, pos)
        field, wire = tag >> 3, tag & 7
        if field == 1 and wire == 2:  # Features
            flen, pos = _read_varint(mv, pos)
            fbuf = mv[pos:pos + flen]
            pos += flen
            fp = 0
            while fp < flen:
                ftag, fp = _read_varint(fbuf, fp)
                ff, fw = ftag >> 3, ftag & 7
                if ff == 1 and fw == 2:  # map<string, Feature> entry
                    mlen, fp = _read_varint(fbuf, fp)
                    mbuf = fbuf[fp:fp + mlen]
                    fp += mlen
                    mp = 0
                    key = ""
                    val = ([], [])
                    while mp < mlen:
                        mtag, mp = _read_varint(mbuf, mp)
                        mf, mw = mtag >> 3, mtag & 7
                        if mf == 1 and mw == 2:
                            klen, mp = _read_varint(mbuf, mp)
                            key = bytes(mbuf[mp:mp + klen]).decode("utf-8", errors="replace")
                            mp += klen
                        elif mf == 2 and mw == 2:
                            vlen, mp = _read_varint(mbuf, mp)
                            val = _decode_feature(mbuf[mp:mp + vlen])
                            mp += vlen
                        else:
                            mp = _skip_field(mbuf, mp, mw)
                    if key:
                        out[key] = val
                else:
                    fp = _skip_field(fbuf, fp, fw)
        else:
            pos = _skip_field(mv, pos, wire)
    return out


def iter_tfrecord_examples(path: pathlib.Path):
    """Yield parsed ``tf.train.Example`` dicts from one ``.tfrecord`` file."""
    with open(path, "rb") as fh:
        while True:
            hdr = fh.read(12)
            if len(hdr) < 12:
                break
            length = struct.unpack("<Q", hdr[:8])[0]
            payload = fh.read(length)
            footer = fh.read(4)
            if len(payload) < length or len(footer) < 4:
                break
            yield parse_tf_example(payload)


def adapt_unity_demo_batch(obs: np.ndarray, act: np.ndarray, *,
                           target_obs_dim: int = 31,
                           unity_scale: float = UNITY_WCOURSE_SCALE) -> tuple[np.ndarray, np.ndarray]:
    """Convert Unity ``donut`` (32-D) / ``donut_no_hint`` (31-D) demo rows to MuJoCo 31-D."""
    obs = np.asarray(obs, dtype=np.float32)
    act = np.asarray(act, dtype=np.float32)
    if obs.shape[1] == 32 and target_obs_dim == 31:
        obs = obs[:, 1:]
    # Unity TFRecords store raw sim-unit speeds/distances; MuJoCo stores SI m/s and
    # lidar normalized by 10.0 m. Detect unnormalized Unity ray distances (> 1.5).
    if obs.shape[1] == 31 and obs.shape[0] > 0 and float(np.max(obs[:, 2:])) > 1.5:
        obs = obs.copy()
        obs[:, 0] = obs[:, 0] / unity_scale
        obs[:, 2:] = np.clip(obs[:, 2:] / (unity_scale * MUJOCO_LIDAR_MAX_M), 0.0, 1.0)
        act = act.copy()
        # Unity CarController uses +steer = right; MuJoCo steering hinges use +steer = left.
        act[:, 1] = -act[:, 1]
    return obs, np.clip(act, -1.0, 1.0)


def load_tfrecord_demos(
    directory: str | pathlib.Path,
    max_steps: int,
    *,
    target_obs_dim: int = 31,
    reward_scale: float = 1.0,
) -> dict[str, np.ndarray]:
    """Load up to ``max_steps`` transitions from a TFRecord demo directory."""
    d = pathlib.Path(directory)
    if not d.is_dir():
        raise FileNotFoundError(f"demo directory not found: {directory}")
    files = sorted(p for p in d.iterdir() if p.is_file() and not p.name.startswith("."))
    if not files:
        raise FileNotFoundError(f"no TFRecord files in {directory}")

    obs_l, act_l, rew_l, nxt_l, done_l = [], [], [], [], []
    cap = max(0, int(max_steps))
    for fp in files:
        if cap > 0 and len(obs_l) >= cap:
            break
        prev = None
        for ex in iter_tfrecord_examples(fp):
            o_vals, _ = ex.get("observation", ([], []))
            a_vals, _ = ex.get("action", ([], []))
            r_vals, _ = ex.get("reward", ([0.0], []))
            _, st_vals = ex.get("next_step_type", ([], [1]))
            if not o_vals or not a_vals:
                continue
            cur = (
                np.asarray(o_vals, dtype=np.float32),
                np.asarray(a_vals, dtype=np.float32),
                float(r_vals[0]) if r_vals else 0.0,
                int(st_vals[0]) if st_vals else 1,
            )
            if prev is not None:
                po, pa, pr, pst = prev
                is_done = 1.0 if pst == LAST_STEP_TYPE else 0.0
                obs_l.append(po)
                act_l.append(pa)
                rew_l.append(pr * float(reward_scale))
                nxt_l.append(cur[0])
                done_l.append(is_done)
                if cap > 0 and len(obs_l) >= cap:
                    break
            # Do not link a LAST terminal observation across an episode boundary.
            prev = None if cur[3] == LAST_STEP_TYPE else cur

    if not obs_l:
        raise RuntimeError(f"no transitions parsed from {directory}")

    obs_arr = np.stack(obs_l, axis=0)
    nxt_arr = np.stack(nxt_l, axis=0)
    act_arr = np.stack(act_l, axis=0)
    obs_arr, act_arr = adapt_unity_demo_batch(obs_arr, act_arr, target_obs_dim=target_obs_dim)
    nxt_arr, _ = adapt_unity_demo_batch(nxt_arr, act_arr, target_obs_dim=target_obs_dim)
    return {
        "obs": obs_arr,
        "act": act_arr,
        "rew": np.asarray(rew_l, dtype=np.float32),
        "next_obs": nxt_arr,
        "done": np.asarray(done_l, dtype=np.float32),
    }


def load_npz_demos(path: str | pathlib.Path, max_steps: int, *, reward_scale: float = 1.0) -> dict[str, np.ndarray]:
    """Load native MuJoCo ``.npz`` transitions capped at ``max_steps``."""
    data = np.load(str(path))
    n = len(data["obs"])
    cap = min(n, int(max_steps)) if max_steps > 0 else n
    return {
        "obs": np.asarray(data["obs"][:cap], dtype=np.float32),
        "act": np.clip(np.asarray(data["act"][:cap], dtype=np.float32), -1.0, 1.0),
        "rew": np.asarray(data["rew"][:cap], dtype=np.float32) * float(reward_scale),
        "next_obs": np.asarray(data["next_obs"][:cap], dtype=np.float32),
        "done": np.asarray(data["done"][:cap], dtype=np.float32),
    }


def actor_obs(obs) -> torch.Tensor:
    """Policy observation tensor from a raw tensor or an mjlab TensorDict."""
    if isinstance(obs, torch.Tensor):
        return obs
    if hasattr(obs, "__getitem__"):
        return obs["actor"] if "actor" in obs else obs["policy"]
    return obs


def manual_reset_enabled(env) -> bool:
    """True when ``step`` leaves finished envs in the state the action reached."""
    raw = env.unwrapped if hasattr(env, "unwrapped") else env
    cfg = getattr(raw, "cfg", None)
    return getattr(cfg, "auto_reset", True) is False


def bootstrap_done(dones, extras, *,
                   manual_reset: bool) -> torch.Tensor:
    """1 where the Q target must stop.

    Time-limit truncations keep their value only when ``next_obs`` is still the
    state on the track. After mjlab's default auto-reset, that slot is already
    the next episode, so a timeout is stored as terminal too.
    """
    done = torch.as_tensor(dones).reshape(-1).bool()
    if not manual_reset:
        return done.float()
    time_outs = extras.get("time_outs") if isinstance(extras, dict) else None
    if time_outs is None:
        return done.float()
    timed_out = torch.as_tensor(time_outs, device=done.device).reshape(-1).bool()
    return (done & ~timed_out).float()


def reset_done_envs(env, dones) -> None:
    """Reset finished envs after a step that left them in their terminal state."""
    done = torch.as_tensor(dones).reshape(-1).bool()
    if not bool(done.any()):
        return
    raw = env.unwrapped if hasattr(env, "unwrapped") else env
    ids = done.nonzero(as_tuple=False).flatten()
    device = getattr(raw, "device", ids.device)
    raw.reset(env_ids=ids.to(device=device, dtype=torch.long))


def collect_checkpoint_demos(
    env,
    checkpoint: str | pathlib.Path,
    task_id: str,
    max_steps: int,
    device: str,
    *,
    reward_scale: float = 1.0,
) -> dict[str, torch.Tensor]:
    """Roll out a saved PPO or AWAC policy in the vecenv wrapper.

    ``env`` must be the ``RslRlVecEnvWrapper`` (the same object ``evaluate.py``
    steps). The policy receives that wrapper's observation dict. Stored
    ``next_obs`` is the state the action reached; time-limits stay bootstrappable
    when ``auto_reset`` is off.
    """
    from jetracer_mujoco.sac_awac import load_policy_for_inference

    policy = load_policy_for_inference(task_id, env, checkpoint, device=device)
    manual_reset = manual_reset_enabled(env)
    cap = max(1, int(max_steps))
    obs_l, act_l, rew_l, nxt_l, done_l = [], [], [], [], []
    raw_obs, _ = env.reset()
    total = 0
    n_crash = 0
    while total < cap:
        # inference_mode must not wrap env.step/reset: mjlab sensor buffers
        # allocated inside it cannot be written on the next reset. The policy
        # sees a clone so it cannot mark the env's own observation tensors.
        pol_obs = raw_obs.clone() if hasattr(raw_obs, "clone") else raw_obs
        with torch.inference_mode():
            raw_act = policy(pol_obs)
        act = torch.clamp(raw_act.detach().clone(), -1.0, 1.0)
        raw_nxt, rew, dones, extras = env.step(act)
        obs = actor_obs(raw_obs)
        nxt = actor_obs(raw_nxt)
        term = bootstrap_done(dones, extras, manual_reset=manual_reset)
        take = min(int(obs.shape[0]), cap - total)
        obs_l.append(obs[:take].detach().clone())
        act_l.append(act[:take].detach())
        rew_l.append((rew.reshape(-1)[:take] * float(reward_scale)).detach().clone())
        nxt_l.append(nxt[:take].detach().clone())
        done_l.append(term[:take].detach().clone())
        n_crash += int(term[:take].sum().item())
        total += take
        if manual_reset:
            reset_done_envs(env, dones)
            raw_obs = env.get_observations()
        else:
            raw_obs = raw_nxt
        if hasattr(policy, "reset") and torch.as_tensor(dones).reshape(-1).bool().any():
            policy.reset(torch.as_tensor(dones).reshape(-1).bool())
    rews = torch.cat(rew_l, dim=0)
    print(
        f"[awac_sac] teacher rollout: steps={total} mean_reward={float(rews.mean()):.4f} "
        f"crash_transitions={n_crash} manual_reset={manual_reset}",
        flush=True,
    )
    return {
        "obs": torch.cat(obs_l, dim=0),
        "act": torch.cat(act_l, dim=0),
        "rew": rews,
        "next_obs": torch.cat(nxt_l, dim=0),
        "done": torch.cat(done_l, dim=0),
    }
