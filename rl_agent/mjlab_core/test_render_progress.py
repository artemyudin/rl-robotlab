"""CPU-only tests for the checkpoint clip watcher lifecycle."""
import pathlib
import sys

import numpy as np
import torch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from mjlab_core.render_progress import ClipRenderer, keep_watching  # noqa: E402


def test_keep_watching_while_parent_alive():
    assert keep_watching(parent_pid=42, current_ppid=42)


def test_stop_when_reparented_to_init():
    assert not keep_watching(parent_pid=42, current_ppid=1)


def test_keep_watching_when_worker_is_docker_init():
    # beni-trainer / duck-trainer run as PID 1; orphaning is not observable.
    assert keep_watching(parent_pid=1, current_ppid=1)


def test_clip_renderer_stop_on_done(tmp_path):
    class _FakeEnv:
        def __init__(self):
            self.step_num = 0

        def reset(self):
            return torch.zeros((1, 2)), {}

        def step(self, _action):
            self.step_num += 1
            done = torch.tensor([self.step_num == 4])
            return torch.zeros((1, 2)), torch.zeros(1), done, {}

    class _FakeRawEnv:
        step_dt = 0.1

        def render(self):
            return np.zeros((32, 32, 3), dtype=np.uint8)

    class _FakeRunner:
        def load(self, *_a, **_kw):
            pass

        def get_inference_policy(self, **_kw):
            return lambda obs: obs

    frames = []

    class _FakeMedia:
        def __init__(self, *_a, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            pass

        def add(self, img):
            frames.append(img)

    import mjlab_core.render_progress as rp
    orig_media = rp.Media
    rp.Media = _FakeMedia
    try:
        r = ClipRenderer("Fake-Task", seconds=5, device="cpu", clip_dir="clips", stop_on_done=True)
        r._env = _FakeEnv()
        r._raw_env = _FakeRawEnv()
        r._runner = _FakeRunner()
        r.fps = 10
        r._font = rp.font(14)
        ckpt = tmp_path / "model_10.pt"
        ckpt.write_bytes(b"")
        out = r.clip(ckpt)
        assert out == tmp_path / "clips" / "clip_10.mp4"
        assert len(frames) == 3  # stopped before frame 4's post-reset teleport
    finally:
        rp.Media = orig_media
