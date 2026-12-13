"""Training-time fall rate parsed from the trainer's Episode_Termination/* lines."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from mjlab_core import launch  # noqa: E402

# Shape of an rsl_rl/mjlab iteration block (ANSI header included).
BLOCK = """\x1b[1m                          Learning iteration {it}/5997                          \x1b[0m
                    Mean episode length: 1364.44
Episode_Termination/out_of_terrain_bounds: {oob}
          Episode_Termination/fell_over: {fell}
           Episode_Termination/time_out: {timeout}
"""


def feed(tracker, text):
    for line in text.splitlines():
        tracker.feed(launch.parse_progress(line))


def test_parse_progress_reads_termination_lines():
    assert launch.parse_progress("          Episode_Termination/fell_over: 1.6250") == {
        "termination": ("fell_over", 1.625)}
    # The config table at the end of a log is not a termination line.
    assert launch.parse_progress("|   1   | fell_over |  False   |") == {}


def test_rate_is_non_timeout_share_and_lags_one_iteration():
    t = launch.TrainFallRate()
    feed(t, BLOCK.format(it=1, oob=0.0, fell=1.0, timeout=3.0))
    assert t.value() is None  # block 1 is not complete until the next header
    feed(t, BLOCK.format(it=2, oob=0.0417, fell=1.625, timeout=1.5))
    assert t.value() == 0.25
    feed(t, "\x1b[1m Learning iteration 3/5997 \x1b[0m")
    # (1 + 1.625 + 0.0417) / (4 + 3.1667)
    assert abs(t.value() - 2.6667 / 7.1667) < 1e-4


def test_window_drops_old_iterations():
    t = launch.TrainFallRate(window=2)
    feed(t, BLOCK.format(it=1, oob=0, fell=4, timeout=0))   # all falls
    feed(t, BLOCK.format(it=2, oob=0, fell=0, timeout=4))
    feed(t, BLOCK.format(it=3, oob=0, fell=0, timeout=4))
    feed(t, "Learning iteration 4/10")
    assert t.value() == 0.0


def test_no_terminations_yet_reports_nothing():
    t = launch.TrainFallRate()
    feed(t, "Learning iteration 1/10\nMean reward: 3.0\nLearning iteration 2/10")
    assert t.value() is None
