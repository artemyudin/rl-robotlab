"""PyTorch AWAC + capped expert-demo SAC training runner for JetRacer (MuJoCo).

Invoked by ``jetracer_mujoco/train_entry.py`` when the experiment design sets
``algorithm = "awac_sac"`` (or ``awac_lambda > 0``). Uses ``ManagerBasedRlEnv``
on GPU, writes ``model_<iter>.pt`` checkpoints, ``events.out.tfevents.*``
curves, and ``Learning iteration X/Y`` stdout blocks matching ``rsl_rl`` so the
dashboard, ``export.py``, ``evaluate.py``, ``render_progress.py``, and
``Insights`` all work identically.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
import pathlib
import sys
import time

import torch
from torch.utils.tensorboard import SummaryWriter

_RL_AGENT = str(pathlib.Path(__file__).resolve().parents[1])
if _RL_AGENT not in sys.path:
    sys.path.insert(0, _RL_AGENT)

import mjlab.tasks  # noqa: E402,F401
import jetracer.tasks  # noqa: E402,F401
from mjlab.envs import ManagerBasedRlEnv  # noqa: E402
from mjlab.rl import RslRlVecEnvWrapper  # noqa: E402
from mjlab.utils.torch import configure_torch_backends  # noqa: E402

from jetracer_mujoco import demo_loader, experiment_design  # noqa: E402
from jetracer_mujoco import evaluate as jm_evaluate  # noqa: E402
from mjlab_core.evaluate import EpisodeCounters  # noqa: E402
from jetracer_mujoco.replay import TwoTableReplayBuffer  # noqa: E402
from jetracer_mujoco.sac_awac import AwacSacAgent  # noqa: E402
from mjlab_core import train_entry as _core_entry  # noqa: E402


def _read_exp_fields() -> dict:
    p = os.environ.get("MJLAB_EXPERIMENT_DESIGN")
    if not p or not pathlib.Path(p).is_file():
        return {}
    doc = json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    return experiment_design.validate(doc.get("fields") or {})


def _accumulate_log(env_log, log_accum: dict, log_counts: dict) -> None:
    """Add scalar entries of an mjlab ``extras["log"]`` dict to running sums."""
    if not isinstance(env_log, dict):
        return
    for k, v in env_log.items():
        if isinstance(v, (int, float)) or (isinstance(v, torch.Tensor) and v.numel() == 1):
            log_accum[k] = log_accum.get(k, 0.0) + float(v)
            log_counts[k] = log_counts.get(k, 0) + 1


def _load_demos(fields: dict, env, task_id: str, device: str) -> dict | None:
    prefill = int(fields.get("demo_prefill_count", 50000))
    if prefill <= 0:
        return None
    reward_scale = float(fields.get("reward_scale_factor", 1.0))
    demo_ckpt = fields.get("demo_checkpoint")
    if demo_ckpt:
        print(f"[awac_sac] collecting up to {prefill} expert steps from checkpoint {demo_ckpt}", flush=True)
        return demo_loader.collect_checkpoint_demos(
            env, demo_ckpt, task_id, prefill, device, reward_scale=reward_scale,
        )
    demo_path = os.environ.get("MJLAB_DEMO_PATH") or fields.get("demo_path")
    if not demo_path:
        return None
    p = pathlib.Path(demo_path)
    print(f"[awac_sac] loading expert demos from {p} (prefill cap={prefill})", flush=True)
    if p.suffix == ".npz":
        return demo_loader.load_npz_demos(p, prefill, reward_scale=reward_scale)
    return demo_loader.load_tfrecord_demos(p, prefill, target_obs_dim=31, reward_scale=reward_scale)


def run_sac_awac(args, fields: dict) -> None:
    configure_torch_backends()
    _core_entry.install_hooks()
    # install_hooks wraps the registry. Names bound at import time stay the originals,
    # so reward designs and start_mode never reached this runner until this re-read.
    import mjlab.tasks.registry as registry

    env_cfg = registry.load_env_cfg(args.task_id, play=False)
    agent_cfg = registry.load_rl_cfg(args.task_id)
    num_envs = int(args.num_envs or fields.get("num_envs") or 64)
    # Off-policy SAC runs cleanly with moderate env batching (default 64 if 4096 came from PPO).
    if args.num_envs is None and "num_envs" not in fields:
        num_envs = 64
    env_cfg.scene.num_envs = num_envs
    # Q targets need the state the action reached. mjlab's default auto-reset
    # overwrites that with the next episode before step() returns.
    if hasattr(env_cfg, "auto_reset"):
        env_cfg.auto_reset = False
    if args.seed is not None:
        torch.manual_seed(int(args.seed))
        env_cfg.seed = int(args.seed)

    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    env = RslRlVecEnvWrapper(ManagerBasedRlEnv(cfg=env_cfg, device=device), clip_actions=1.0)
    manual_reset = demo_loader.manual_reset_enabled(env)
    print(f"[awac_sac] manual_reset={manual_reset} (timeouts keep a bootstrap only when true)", flush=True)
    obs0 = demo_loader.actor_obs(env.get_observations())
    obs_dim = int(obs0.shape[-1])
    act_dim = int(env.num_actions)

    max_iterations = int(args.max_iterations or fields.get("max_iterations") or 1000)
    save_interval = int(args.save_interval or fields.get("save_interval") or 100)
    steps_per_iter = int(fields.get("num_steps_per_env") or getattr(agent_cfg, "num_steps_per_env", 24))
    grad_steps_per_iter = int(fields.get("gradient_steps_per_iter") or steps_per_iter)
    batch_size = int(fields.get("batch_size") or 256)
    online_cap = int(fields.get("replay_buffer_capacity") or 75000)
    demo_min_keep = int(fields.get("demo_min_keep") or 0)
    demo_prefill = int(fields.get("demo_prefill_count") if "demo_prefill_count" in fields else 50000)
    demo_sample_ratio = float(fields.get("demo_sample_ratio") or 0.0)
    reward_scale = float(fields.get("reward_scale_factor") or 1.0)
    bc_steps = int(fields.get("bc_pretrain_steps") or 0)
    critic_warmup = int(fields.get("critic_warmup_steps") or 0)

    awac_lambda = float(fields.get("awac_lambda") or 0.0)
    awac_beta = float(fields.get("awac_beta") or 1.0)
    awac_weight_clip = float(fields.get("awac_weight_clip") or 20.0)
    awac_decay = int(fields.get("awac_lambda_decay_steps") or 0)

    agent = AwacSacAgent(
        obs_dim, act_dim, device,
        actor_hidden_dims=tuple(fields.get("actor_hidden_dims") or (256, 128, 64)),
        critic_hidden_dims=tuple(fields.get("critic_hidden_dims") or (256, 128, 64)),
        activation=str(fields.get("activation") or "elu"),
        actor_lr=float(fields.get("learning_rate") or 3e-4),
        critic_lr=float(fields.get("critic_learning_rate") or fields.get("learning_rate") or 3e-4),
        alpha_lr=float(fields.get("alpha_learning_rate") or 3e-4),
        initial_alpha=float(fields.get("initial_alpha") or 0.2),
        gamma=float(fields.get("gamma") or 0.99),
        tau=float(fields.get("target_update_tau") or 0.005),
        awac_lambda=awac_lambda,
        awac_beta=awac_beta,
        awac_weight_clip=awac_weight_clip,
        awac_lambda_decay_steps=awac_decay,
    )

    replay = TwoTableReplayBuffer(
        online_cap, obs_dim, act_dim, device,
        demo_capacity=demo_min_keep, demo_sample_ratio=demo_sample_ratio,
    )

    start_iter = 0
    if args.checkpoint:
        ckpt = torch.load(args.checkpoint, map_location=device, weights_only=False)
        agent.load_state_dict(ckpt)
        start_iter = int(ckpt.get("iteration", 0)) + 1
        print(f"[awac_sac] resumed from {args.checkpoint} at iteration {start_iter}", flush=True)

    demos = _load_demos(fields, env, args.task_id, device)
    if demos is not None:
        loaded = replay.prefill_demos(demos, demo_prefill)
        if demo_min_keep > 0:
            print(f"[awac_sac] replay = TWO TABLES (online cap={online_cap}, demo cap={demo_min_keep}, "
                  f"loaded={loaded}, ratio={demo_sample_ratio:.3f}, awac_lambda={awac_lambda})", flush=True)
        else:
            print(f"[awac_sac] replay = SINGLE TABLE (cap={online_cap}, prefilled={loaded})", flush=True)
        with torch.no_grad():
            agent.obs_norm.update(torch.as_tensor(demos["obs"], dtype=torch.float32, device=device))

        if start_iter == 0 and bc_steps > 0 and replay.demo is not None and replay.demo.size > 0:
            bc_loss = 0.0
            for s_i in range(1, bc_steps + 1):
                db = replay.sample_demo_batch(batch_size)
                bc_loss = agent.bc_step(db)
                if critic_warmup > 0 and s_i <= critic_warmup:
                    agent.update(db, update_actor=False)
            print(f"[awac_sac] BC pretrain ({bc_steps} steps, critic_warmup={critic_warmup}): "
                  f"last mse={bc_loss:.4f}", flush=True)
    elif awac_lambda > 0.0:
        raise RuntimeError("awac_lambda > 0 requires expert demos (demo_id or demo_checkpoint)")

    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    run_name = args.run_name or f"awac_{stamp}"
    root = pathlib.Path("logs") / "rsl_rl" / "jetracer_track"
    # The worker latches the first logs dir matching this run name. A restart
    # already has one, so write there instead of opening a second directory.
    existing = sorted(root.glob(f"*_{run_name}")) if args.run_name else []
    run_dir = existing[-1] if existing else root / f"{stamp}_{run_name}"
    run_dir.mkdir(parents=True, exist_ok=True)
    print(f"[awac_sac] run_dir={run_dir}", flush=True)
    writer = SummaryWriter(log_dir=str(run_dir), flush_secs=5)

    raw_obs, _ = env.reset()
    obs = demo_loader.actor_obs(raw_obs)
    ep_ret = torch.zeros(num_envs, device=device)
    ep_len = torch.zeros(num_envs, device=device)
    recent_rets, recent_lens = [], []
    # Gates per finished episode (W-course): Train/goals_total, Train/goals_last30.
    goal_counter = EpisodeCounters(jm_evaluate.EPISODE_COUNTERS)
    total_steps = start_iter * steps_per_iter * num_envs
    started = time.time()
    last_metrics = {"critic_loss": 0.0, "actor_loss": 0.0, "awac_bc_loss": 0.0,
                    "alpha": float(agent.alpha.item()), "awac_lambda": agent.current_lambda()}

    for it in range(start_iter, max_iterations):
        it_start = time.time()
        log_accum, log_counts = {}, {}
        for _ in range(steps_per_iter):
            with torch.no_grad():
                agent.obs_norm.update(obs)
                act = agent.act(obs, deterministic=False)
            raw_nxt, rew, dones, extras = env.step(act)
            nxt_pre = demo_loader.actor_obs(raw_nxt)
            done = torch.as_tensor(dones).reshape(-1).bool()
            term = demo_loader.bootstrap_done(dones, extras, manual_reset=manual_reset)
            replay.add_online(obs, act, rew * reward_scale, nxt_pre, term)
            ep_ret += rew
            ep_len += 1
            if done.any():
                recent_rets.extend(ep_ret[done].tolist())
                recent_lens.extend(ep_len[done].tolist())
                recent_rets = recent_rets[-100:]
                recent_lens = recent_lens[-100:]
                ep_ret[done] = 0
                ep_len[done] = 0
            _accumulate_log(extras.get("log") if isinstance(extras, dict) else None, log_accum, log_counts)
            # Before the reset: finished envs still hold their episode's counts.
            goal_counter.record(env.unwrapped if hasattr(env, "unwrapped") else env, done)
            if manual_reset:
                demo_loader.reset_done_envs(env, dones)
                # reset() writes the finished episodes' Episode_Reward /
                # Episode_Termination / Episode_Metrics (e.g. goals) into a
                # fresh extras["log"]; step()'s dict never sees them here.
                if done.any():
                    raw = env.unwrapped if hasattr(env, "unwrapped") else env
                    _accumulate_log(getattr(raw, "extras", {}).get("log"), log_accum, log_counts)
                obs = demo_loader.actor_obs(env.get_observations())
            else:
                obs = nxt_pre
            total_steps += num_envs

        collect_dt = time.time() - it_start
        learn_start = time.time()
        if replay.online.size >= batch_size:
            for _ in range(grad_steps_per_iter):
                rl_b = replay.sample_rl_batch(batch_size)
                demo_b = replay.sample_demo_batch(batch_size) if awac_lambda > 0.0 else None
                last_metrics = agent.update(rl_b, demo_b, update_actor=True)
        learn_dt = time.time() - learn_start

        it_dt = max(time.time() - it_start, 1e-6)
        sps = int((steps_per_iter * num_envs) / it_dt)
        mean_rew = sum(recent_rets) / len(recent_rets) if recent_rets else float(ep_ret.mean())
        mean_len = sum(recent_lens) / len(recent_lens) if recent_lens else float(ep_len.mean())

        writer.add_scalar("Train/mean_reward", mean_rew, it)
        writer.add_scalar("Train/mean_episode_length", mean_len, it)
        writer.add_scalar("Loss/value_function", last_metrics["critic_loss"], it)
        writer.add_scalar("Loss/surrogate", last_metrics["actor_loss"], it)
        writer.add_scalar("Loss/awac_bc", last_metrics["awac_bc_loss"], it)
        writer.add_scalar("Loss/alpha", last_metrics["alpha"], it)
        writer.add_scalar("Loss/awac_lambda", last_metrics["awac_lambda"], it)
        writer.add_scalar("Perf/total_fps", sps, it)
        for k, tot in log_accum.items():
            writer.add_scalar(k, tot / log_counts[k], it)
        goal_stats = {f"Train/{k}": v for k, v in goal_counter.summary().items()}
        for k, v in goal_stats.items():
            writer.add_scalar(k, v, it)

        elapsed = int(time.time() - started)
        print(
            f"\n{'#' * 80}\n"
            f"                       Learning iteration {it}/{max_iterations}\n\n"
            f"                               Run name: {run_name}\n"
            f"                            Total steps: {total_steps}\n"
            f"                       Steps per second: {sps}\n"
            f"                        Collection time: {collect_dt:.3f}s\n"
            f"                          Learning time: {learn_dt:.3f}s\n"
            f"                        Mean value loss: {last_metrics['critic_loss']:.4f}\n"
            f"                    Mean surrogate loss: {last_metrics['actor_loss']:.4f}\n"
            f"                         AWAC BC loss: {last_metrics['awac_bc_loss']:.4f}\n"
            f"                            Mean reward: {mean_rew:.2f}\n"
            f"                    Mean episode length: {mean_len:.2f}\n"
            + "".join(f"{k:>38}: {tot / log_counts[k]:.4f}\n" for k, tot in sorted(log_accum.items()))
            + "".join(f"{k:>38}: {v}\n" for k, v in goal_stats.items())
            + f"{'-' * 80}\n"
            f"                         Iteration time: {it_dt:.2f}s\n"
            f"                           Time elapsed: {elapsed}s\n",
            flush=True,
        )

        if (it + 1) % save_interval == 0 or it + 1 == max_iterations:
            state = agent.state_dict()
            state["iteration"] = it
            torch.save(state, run_dir / f"model_{it}.pt")

    writer.flush()
    writer.close()
    env.close()


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task_id")
    parser.add_argument("--env.scene.num-envs", dest="num_envs", type=int, default=None)
    parser.add_argument("--agent.max-iterations", dest="max_iterations", type=int, default=None)
    parser.add_argument("--agent.save-interval", dest="save_interval", type=int, default=None)
    parser.add_argument("--agent.run-name", dest="run_name", default=None)
    parser.add_argument("--agent.seed", dest="seed", type=int, default=None)
    parser.add_argument("--agent.checkpoint", dest="checkpoint", default=None)
    parser.add_argument("--agent.logger", dest="logger", default="tensorboard")
    parser.add_argument("--agent.resume", dest="resume", default=None)
    args, _ = parser.parse_known_args(argv)
    run_sac_awac(args, _read_exp_fields())


if __name__ == "__main__":
    main()
