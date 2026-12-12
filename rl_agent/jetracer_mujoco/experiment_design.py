"""Experiment designs for JetRacer (MuJoCo): PPO, rollout, network and env overrides."""
import pathlib
import sys

_RL_AGENT = str(pathlib.Path(__file__).resolve().parents[1])
if _RL_AGENT not in sys.path:
    sys.path.insert(0, _RL_AGENT)

from mjlab_core import experiment_design as _core  # noqa: E402
from mjlab_core.experiment_design import (  # noqa: E402,F401
    ExperimentDesignError, apply_env, field as _field,
)

ROBOT = "jetracer_mujoco"
REGISTRY_ID = f"experiment_design:{ROBOT}"
DEFAULT_DESIGN_ID = "jetracer_mujoco-experiment-default"
ACTIVATIONS = ["elu", "relu", "selu", "tanh", "gelu", "silu", "mish"]
NETWORK_FIELDS = ("actor_hidden_dims", "critic_hidden_dims", "activation")

SCHEMA = {
    "_section_ppo": "PPO",
    "learning_rate": _field("float", "agent", "Adam learning rate.", min=1e-6, max=1.0,
                            path="algorithm.learning_rate"),
    "lr_schedule": _field("enum", "agent", "adaptive or fixed learning-rate schedule.",
                          choices=["adaptive", "fixed"], path="algorithm.schedule"),
    "desired_kl": _field("float", "agent", "Target KL for the adaptive schedule.", min=1e-4, max=1.0,
                         path="algorithm.desired_kl"),
    "entropy_coef": _field("float", "agent", "Entropy bonus.", min=0.0, max=1.0,
                           path="algorithm.entropy_coef"),
    "gamma": _field("float", "agent", "Discount factor.", min=0.0, max=1.0, path="algorithm.gamma"),
    "lam": _field("float", "agent", "GAE lambda.", min=0.0, max=1.0, path="algorithm.lam"),
    "clip_param": _field("float", "agent", "PPO ratio clip.", min=0.01, max=1.0,
                         path="algorithm.clip_param"),
    "num_learning_epochs": _field("int", "agent", "Passes per batch.", min=1, max=50,
                                  path="algorithm.num_learning_epochs"),
    "num_mini_batches": _field("int", "agent", "Mini-batches per pass.", min=1, max=256,
                               path="algorithm.num_mini_batches"),
    "value_loss_coef": _field("float", "agent", "Critic loss weight.", min=0.0, max=10.0,
                              path="algorithm.value_loss_coef"),
    "max_grad_norm": _field("float", "agent", "Gradient clip.", min=0.01, max=100.0,
                            path="algorithm.max_grad_norm"),
    "init_noise_std": _field("float", "agent", "Initial action noise std.", min=0.01, max=5.0,
                             path="actor.distribution_cfg.init_std"),

    "_section_rollout": "Rollout and budget",
    "num_envs": _field("int", "job", "Parallel envs. Overridden by the job. Default 4096.", min=1, max=16384),
    "num_steps_per_env": _field("int", "agent", "Steps per env per iteration. Default 24.", min=4, max=256,
                                path="num_steps_per_env"),
    "max_iterations": _field("int", "job", "PPO iterations. Overridden by the job. Default 1000.",
                             min=1, max=1_000_000),
    "save_interval": _field("int", "job", "Checkpoint interval. Overridden by the job. Default 100.",
                            min=1, max=100_000),
    "seed": _field("int", "job", "PPO seed. Overridden by the job.", min=0, max=2**31 - 1),

    "_section_network": "Network",
    "actor_hidden_dims": _field("json", "agent", "Actor MLP widths.", path="actor.hidden_dims"),
    "critic_hidden_dims": _field("json", "agent", "Critic MLP widths.", path="critic.hidden_dims"),
    "activation": _field("enum", "agent", "Activation for both MLPs.", choices=ACTIVATIONS,
                         path="actor.activation"),

    "_section_env": "Environment",
    "episode_length_s": _field("float", "env", "Episode timeout in seconds.", min=1.0, max=600.0),
    "start_mode": _field(
        "enum", "env",
        "Where on the track episodes reset: spawn (default), uniform (all around loop), lap_fractions, or goals.",
        choices=["spawn", "uniform", "lap_fractions", "goals"],
    ),
    "start_positions": _field(
        "json", "env",
        "Start locations: list of lap fractions in [0, 1) (e.g. [0.0, 0.25, 0.5, 0.75]) or 1-based goal indices (e.g. [1, 10, 25]).",
    ),

    "_section_awac": "AWAC + Capped Expert Demos (SAC)",
    "algorithm": _field(
        "enum", "sac",
        "Training algorithm: ppo (default rsl_rl) or awac_sac (PyTorch SAC with capped expert demo AWAC).",
        choices=["ppo", "awac_sac"],
    ),
    "awac_lambda": _field(
        "float", "sac",
        "AWAC advantage-weighted BC weight on the SAC actor loss (0 = plain SAC; >0 enables AWAC on protected demos).",
        min=0.0, max=10.0,
    ),
    "awac_beta": _field(
        "float", "sac",
        "AWAC advantage temperature in exp(A / beta). Lower = sharper preference for better-than-policy demo actions.",
        min=0.01, max=100.0,
    ),
    "awac_weight_clip": _field(
        "float", "sac",
        "Upper clip on the AWAC advantage weight exp(A / beta) for stability.",
        min=1.0, max=1000.0,
    ),
    "awac_lambda_decay_steps": _field(
        "int", "sac",
        "Linearly decay awac_lambda to 0 over this many SAC gradient updates (0 = constant).",
        min=0, max=10_000_000,
    ),
    "demo_min_keep": _field(
        "int", "sac",
        "Protected expert demo cap: 0 = single FIFO table; >0 = two-table mode keeping up to this many demos forever.",
        min=0, max=10_000_000,
    ),
    "demo_prefill_count": _field(
        "int", "sac",
        "Max expert demo steps to load at job start (default 50000; capped by demo_min_keep in two-table mode).",
        min=0, max=10_000_000,
    ),
    "demo_sample_ratio": _field(
        "float", "sac",
        "Two-table mode: fraction of each RL batch drawn from the protected demo table (0-1).",
        min=0.0, max=1.0,
    ),
    "demo_checkpoint": _field(
        "string", "sac",
        "Optional MuJoCo model_<N>.pt checkpoint to roll out native expert demos from instead of TFRecords.",
    ),
    "bc_pretrain_steps": _field(
        "int", "sac",
        "Supervised BC pretrain steps on the protected demo table before SAC starts (0 = off).",
        min=0, max=1_000_000,
    ),
    "critic_warmup_steps": _field(
        "int", "sac",
        "Critic-only SAC updates on demo batches during BC pretrain (0 = off).",
        min=0, max=1_000_000,
    ),
    "replay_buffer_capacity": _field(
        "int", "sac",
        "Online FIFO replay table capacity for AWAC-SAC (default 75000).",
        min=1000, max=10_000_000,
    ),
    "batch_size": _field(
        "int", "sac",
        "SAC/AWAC mini-batch size (default 256).",
        min=1, max=16384,
    ),
    "gradient_steps_per_iter": _field(
        "int", "sac",
        "SAC/AWAC gradient updates per iteration (default = num_steps_per_env).",
        min=1, max=1000,
    ),
    "critic_learning_rate": _field(
        "float", "sac",
        "Adam learning rate for the twin Q-critics (defaults to learning_rate).",
        min=1e-7, max=1.0,
    ),
    "alpha_learning_rate": _field(
        "float", "sac",
        "Adam learning rate for the SAC entropy coefficient alpha.",
        min=1e-7, max=1.0,
    ),
    "initial_alpha": _field(
        "float", "sac",
        "Starting SAC entropy coefficient alpha (default 0.2).",
        min=1e-6, max=100.0,
    ),
    "target_update_tau": _field(
        "float", "sac",
        "Polyak averaging factor for target Q-critics (default 0.005).",
        min=0.0, max=1.0,
    ),
    "reward_scale_factor": _field(
        "float", "sac",
        "Multiplier applied to rewards before entering the Q-target (default 1.0).",
        min=0.0, max=1000.0,
    ),
}


def field_keys():
    return _core.field_keys(SCHEMA)


def schema_for_endpoint():
    return _core.schema_for_endpoint(SCHEMA)


def validate(doc):
    return _core.validate(doc, SCHEMA)


def job_settings(fields):
    return _core.job_settings(fields, SCHEMA)


def effective_job(job):
    return _core.effective_job(job, SCHEMA)


def network(fields):
    return _core.network(fields, NETWORK_FIELDS)


def apply_agent(fields, agent_cfg):
    return _core.apply_agent(fields, agent_cfg, SCHEMA)


def check_warm_start(fields, source_fields):
    return _core.check_warm_start(fields, source_fields, NETWORK_FIELDS)


def seed(db, schema_updated_at):
    res = _core.seed(
        db, REGISTRY_ID, ROBOT, SCHEMA, DEFAULT_DESIGN_ID,
        "JetRacer (MuJoCo) task defaults",
        "Sets nothing: every value comes from the mjlab task. Clone it to vary PPO, "
        "AWAC, or the environment.",
        "jetracer_mujoco-worker", schema_updated_at,
    )
    awac_id = "jetracer_mujoco-awac-capped-demos"
    awac_fields = {
        "algorithm": "awac_sac",
        "num_envs": 64,
        "awac_lambda": 0.5,
        "awac_beta": 1.0,
        "awac_weight_clip": 20.0,
        "bc_pretrain_steps": 5000,
        "demo_prefill_count": 50000,
        "demo_min_keep": 50000,
        "demo_sample_ratio": 0.0,
        "replay_buffer_capacity": 75000,
        "batch_size": 256,
    }
    db.experiment_designs.update_one(
        {"_id": awac_id},
        {
            "$set": {
                "robot": ROBOT,
                "name": "AWAC + Capped Demos",
                "version": 1,
                "archived": False,
                "description": "Port of Unity AWAC + BC + protected expert demo cap (two-table replay: demo_min_keep=50000, awac_lambda=0.5, bc_pretrain_steps=5000).",
                "author": "jetracer_mujoco-worker",
                **awac_fields,
                "updated_at": schema_updated_at,
            },
            "$unset": {"fields": ""},
            "$setOnInsert": {"created_at": schema_updated_at},
        },
        upsert=True,
    )
    return res
