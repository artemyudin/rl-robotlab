"""Score a JetRacer (MuJoCo) checkpoint headlessly and write metrics as JSON."""
import pathlib
import sys

_RL_AGENT = str(pathlib.Path(__file__).resolve().parents[1])
if _RL_AGENT not in sys.path:
    sys.path.insert(0, _RL_AGENT)

from mjlab_core.evaluate import main as _core_main  # noqa: E402


def goal_counts(raw_env):
    """Gates crossed so far in each env's episode (``jetracer.tasks.rewards``).

    Read right after a step: finished envs still hold their episode's count
    (it is cleared on the next step). None on tracks without gates.
    """
    return getattr(raw_env, "_jetracer_goals_reached", None)


# eval_results gains goals_total and goals_last30 on gated tracks (W-course).
EPISODE_COUNTERS = {"goals": goal_counts}

if __name__ == "__main__":
    _core_main(register_modules=("jetracer.tasks",), episode_counters=EPISODE_COUNTERS)
