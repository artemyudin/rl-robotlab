"""Unit tests for streaming eval progress parsing and worker job updates."""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from mjlab_core import launch as core_launch  # noqa: E402
from mjlab_core.worker import MjlabRobotConfig, MjlabWorker  # noqa: E402


class _FakeCol:
    def __init__(self):
        self.updates = []

    def update_one(self, flt, update):
        self.updates.append((flt, update["$set"]))

    def update_many(self, flt, update):
        self.updates.append((flt, update["$set"]))

    def find_one(self, *_args, **_kwargs):
        return None


class _FakeDb:
    def __init__(self):
        self.jobs = _FakeCol()
        self.models = _FakeCol()


def test_parse_eval_progress_reads_prefixed_json():
    payload = {
        "phase": "rollout",
        "step": 250,
        "steps": 1001,
        "percent_complete": 25.0,
        "results": {"episodes": 4, "falls": 1, "fall_rate": 0.25, "mean_return": 12.5, "mean_episode_length": 210.0},
    }
    line = f"\x1b[0mEVAL_PROGRESS {json.dumps(payload)}\n"
    assert core_launch.parse_eval_progress(line) == payload
    assert core_launch.parse_eval_progress("Actor Model: RNNModel(...)\n") is None
    assert core_launch.parse_eval_progress("EVAL_PROGRESS {not json}\n") is None


def test_run_eval_streams_partial_results_before_completion(tmp_path):
    db = _FakeDb()
    ckpt = tmp_path / "model_10.pt"
    ckpt.write_text("stub")
    lcfg = core_launch.LaunchConfig(
        default_task="Task-Flat",
        defaults={"eval_num_envs": 16, "eval_steps": 1000},
        steps_per_iteration=24,
        eval_video=False,
    )
    cfg = MjlabRobotConfig(
        robot="openbeni",
        workdir=tmp_path,
        shared_log=tmp_path / "shared.log",
        launch_cfg=lcfg,
        evaluate_script=tmp_path / "evaluate.py",
        render_progress_script=tmp_path / "render.py",
        list_tasks_script=tmp_path / "list_tasks.py",
        gym_id_fn=lambda t: f"openbeni:{t}",
        task_for_job_fn=lambda _d, _j: "Task-Flat",
        sync_gyms_fn=lambda _db, _t: ([], []),
        lint_reward_fn=lambda *_a: {"ok": True},
        seed_reward_fn=lambda *_a: None,
        validate_experiment_fn=lambda j: j,
        effective_job_fn=lambda j: j,
        check_warm_start_fn=lambda *_a: None,
        seed_experiment_fn=lambda *_a: None,
        progress_write_s=0.0,
    )
    worker = MjlabWorker(cfg, db=db)

    partial = {
        "phase": "extra_metrics",
        "step": 1001,
        "steps": 1001,
        "percent_complete": 50.0,
        "results": {
            "episodes": 256,
            "falls": 3,
            "fall_rate": 3 / 256,
            "mean_return": 42.125,
            "mean_episode_length": 980.5,
        },
    }
    final = {**partial["results"], "jump_trials": 64, "jump_takeoff_rate": 0.75}

    def fake_run_process(job_id, argv, log, extra_env=None, on_line=None, on_tick=None):
        out_json = pathlib.Path(argv[argv.index("--out") + 1])
        on_line(f"EVAL_PROGRESS {json.dumps(partial)}\n")
        on_tick()
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(final))
        return "finished", 0, ""

    worker.run_process = fake_run_process
    log = type("Log", (), {"write": lambda self, _s: None})()
    worker.run_eval({"_id": "job1", "task_id": "Task-Flat", "checkpoint": str(ckpt)}, log)

    # First progress update is the live partial update (50%), last job update is final (100%).
    progress_updates = [u for _, u in db.jobs.updates if "percent_complete" in u]
    assert len(progress_updates) >= 2
    first = progress_updates[0]
    assert first["percent_complete"] == 50.0
    assert first["mean_reward"] == 42.125
    assert first["mean_episode_length"] == 980.5
    assert first["eval_results"]["phase"] == "extra_metrics"
    assert first["eval_results"]["episodes"] == 256

    _, last = db.jobs.updates[-1]
    assert last["percent_complete"] == 100
    assert last["eval_results"]["jump_trials"] == 64
    assert db.models.updates[-1][1]["eval_results"]["jump_takeoff_rate"] == 0.75


def test_eval_command_includes_video_flags(tmp_path):
    ckpt = tmp_path / "model_10.pt"
    ckpt.write_text("stub")
    lcfg = core_launch.LaunchConfig(
        default_task="Task-Flat",
        defaults={"eval_num_envs": 256, "eval_steps": 2000},
        steps_per_iteration=24,
        eval_clip_interval=500,
        eval_clip_seconds=5.0,
        eval_stop_on_done=True,
        eval_camera={"distance": 1.7, "elevation": -45},
    )
    argv = core_launch.eval_command(
        {"_id": "j1"}, ckpt, tmp_path / "out.json", tmp_path / "eval.py", lcfg,
        video_dir=tmp_path / "clips", log_dir=tmp_path / "logs",
    )
    assert "--video-dir" in argv
    assert argv[argv.index("--log-dir") + 1] == str(tmp_path / "logs")
    assert argv[argv.index("--clip-interval") + 1] == "500"
    assert argv[argv.index("--camera-distance") + 1] == "1.7"
    assert "--stop-on-done" in argv


def test_eval_clip_recorder_periodic_and_stop_on_done(tmp_path, monkeypatch):
    import numpy as np
    import media as media_mod
    from mjlab_core.evaluate import EvalClipRecorder

    saved = []

    class _FakeMedia:
        def __init__(self, out, fps):
            self.out = pathlib.Path(out)
            self.frames = []

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            saved.append((self.out.name, len(self.frames)))

        def add(self, img):
            self.frames.append(img)

    monkeypatch.setattr(media_mod, "Media", _FakeMedia)

    class _RawEnv:
        step_dt = 0.1  # 10 fps

        def render(self):
            return np.zeros((32, 32, 3), dtype=np.uint8)

    rec = EvalClipRecorder(_RawEnv(), tmp_path, clip_interval=5, clip_seconds=0.3, stop_on_done=True)
    # Clip 0 starts at step 1, ends on step 3 because done0=True (2 frames before crash teleport)
    rec.on_step(1, False)
    rec.on_step(2, False)
    rec.on_step(3, True)
    rec.on_step(4, False)
    rec.on_step(5, False)
    # Next clip starts at step 6 (interval=5 -> start_step=0 + 1 + 5 = 6 -> clip_5.mp4)
    rec.on_step(6, False)
    rec.on_step(7, False)
    rec.on_step(8, False)
    rec.close()

    assert saved == [("clip_0.mp4", 2), ("clip_5.mp4", 3)]


def test_episode_metrics_weighted_per_episode_mean():
    import math

    import torch
    from mjlab_core.evaluate import accumulate_episode_metrics, episode_metric_means

    sums, counts = {}, {}
    # Step A: 3 episodes end averaging 2 goals; Step B: 1 episode ends with 10.
    accumulate_episode_metrics({"Episode_Metrics/goals": torch.tensor(2.0),
                                "Episode_Reward/goal_reached": 9.0}, 3, sums, counts)
    accumulate_episode_metrics({"Episode_Metrics/goals": 10.0}, 1, sums, counts)
    out = episode_metric_means(sums, counts)
    assert out == {"goals_per_episode": (2.0 * 3 + 10.0) / 4}
    assert all(isinstance(v, float) and math.isfinite(v) for v in out.values())


def test_episode_counters_total_and_last_window():
    import torch
    from mjlab_core.evaluate import EpisodeCounters

    env = type("E", (), {})()
    c = EpisodeCounters({"goals": lambda raw: raw.goals}, window=3)
    # Step 1: envs 0 and 2 finish with 4 and 6 gates; env 1 still running.
    env.goals = torch.tensor([4.0, 9.0, 6.0])
    c.record(env, torch.tensor([True, False, True]))
    # Step 2: nothing finishes.
    c.record(env, torch.tensor([False, False, False]))
    # Step 3: env 1 finishes with 9, env 0 with 1.
    env.goals = torch.tensor([1.0, 9.0, 0.0])
    c.record(env, torch.tensor([True, True, False]))
    out = c.summary()
    assert out == {"goals_total": 20, "goals_last3": 6 + 1 + 9}
    assert all(isinstance(v, int) for v in out.values())


def test_episode_counters_edge_cases():
    import torch
    from mjlab_core.evaluate import EpisodeCounters

    env = type("E", (), {})()
    # No counters (other robots), no finished episodes, a None counter (no gates),
    # and NaN values: nothing reported.
    assert EpisodeCounters().summary() == {}
    c = EpisodeCounters({"goals": lambda raw: None})
    c.record(env, torch.tensor([True]))
    assert c.summary() == {}
    env.goals = torch.tensor([float("nan"), 2.0])
    c = EpisodeCounters({"goals": lambda raw: raw.goals})
    c.record(env, torch.tensor([False, False]))
    assert c.summary() == {}
    c.record(env, torch.tensor([True, True]))
    # Fewer than 30 episodes: the window covers all of them.
    assert c.summary() == {"goals_total": 2, "goals_last30": 2}


def test_episode_metrics_edge_cases():
    import torch
    from mjlab_core.evaluate import accumulate_episode_metrics, episode_metric_means

    sums, counts = {}, {}
    # No finished episodes, no log, non-scalar and non-finite values: nothing recorded.
    accumulate_episode_metrics({"Episode_Metrics/goals": 4.0}, 0, sums, counts)
    accumulate_episode_metrics(None, 2, sums, counts)
    accumulate_episode_metrics({"Episode_Metrics/goals": torch.ones(3)}, 2, sums, counts)
    accumulate_episode_metrics({"Episode_Metrics/goals": float("nan")}, 2, sums, counts)
    # Tasks without metric terms (other robots) log none.
    accumulate_episode_metrics({"Episode_Termination/time_out": 1.0}, 2, sums, counts)
    assert episode_metric_means(sums, counts) == {}
