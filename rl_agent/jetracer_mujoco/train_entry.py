"""Train entry for JetRacer (MuJoCo): dispatches between rsl_rl PPO and AWAC-SAC."""
from __future__ import annotations

import json
import os
import pathlib
import sys

_RL_AGENT = str(pathlib.Path(__file__).resolve().parents[1])
if _RL_AGENT not in sys.path:
    sys.path.insert(0, _RL_AGENT)


def _wants_sac_awac() -> bool:
    exp_path = os.environ.get("MJLAB_EXPERIMENT_DESIGN")
    if exp_path and pathlib.Path(exp_path).is_file():
        fields = json.loads(pathlib.Path(exp_path).read_text(encoding="utf-8")).get("fields") or {}
        if fields.get("algorithm") == "awac_sac" or float(fields.get("awac_lambda") or 0.0) > 0.0:
            return True
    if os.environ.get("MJLAB_DEMO_PATH"):
        # If a demo corpus was explicitly attached without specifying PPO, use AWAC-SAC.
        return True
    return False


def main() -> None:
    if _wants_sac_awac():
        from jetracer_mujoco.train_sac import main as sac_main
        sac_main()
    else:
        from mjlab_core.train_entry import main as ppo_main
        ppo_main()


if __name__ == "__main__":
    main()
