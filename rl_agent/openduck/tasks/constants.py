"""Open Duck Mini for mjlab: the raw MJCF in assets/, prepared by
mjlab_core.mjcf_prep (biped feet), with position actuators per motor group, a
standing keyframe and collision settings. Written by the author-task skill."""
from pathlib import Path
import sys

import mujoco

_RL_AGENT = str(Path(__file__).resolve().parents[2])
if _RL_AGENT not in sys.path:
    sys.path.insert(0, _RL_AGENT)

from mjlab.actuator import BuiltinPositionActuatorCfg  # noqa: E402
from mjlab.entity import EntityArticulationInfoCfg, EntityCfg  # noqa: E402
from mjlab.utils.spec_config import CollisionCfg  # noqa: E402
from mjlab_core import mjcf_prep  # noqa: E402

XML = Path(__file__).resolve().parent / "assets" / "robot_motors.xml"
BASE_BODY = "base"
# Upright reward, angular-velocity penalty, COM randomization and the camera.
TORSO_BODY = "trunk_assembly"
IMU_SITE = "imu"
# Foot name -> foot body. Every collision geom of the body is part of the foot
# (named <foot><n>_collision); the <foot> site sits at the middle of its sole.
FEET = {"left_foot": "foot_assembly", "right_foot": "foot_assembly_2"}

# Motor groups: joint-name regexes, torque limit (N·m), reflected inertia (kg·m²).
ACTUATOR_GROUPS = [
    {"joints": (".*_hip_yaw", ".*_hip_roll", ".*_hip_pitch", ".*_knee", ".*_ankle", "neck_pitch", "head_pitch", "head_yaw", "head_roll", ".*_antenna"), "effort_limit": 3.23, "armature": 0.027},
]
# PD gains put each joint at this natural frequency (damping ratio 2).
# 3.5 Hz with armature 0.027 is stiffness ~13, the sts3215 kp (13.37) in the
# Playground servo class. The scaffolder's floor is 5 Hz, which saturates the
# 3.23 N·m limit and the duck falls inside a second.
NATURAL_HZ = 3.5
# Playground home keyframe, then both hips pitched 0.1 rad further forward and
# both ankles 0.15 rad flatter. The raw keyframe leaves the mass ~2 cm from the
# back edge of the right sole, so a held pose tips over inside a second.
DEFAULT_POSE = {"left_hip_yaw": 0.002, "left_hip_roll": 0.053, "left_hip_pitch": -0.73, "left_knee": 1.368, "left_ankle": -0.634, "right_hip_yaw": -0.003, "right_hip_roll": -0.065, "right_hip_pitch": 0.735, "right_knee": 1.379, "right_ankle": -0.646, "neck_pitch": 0.0, "head_pitch": 0.0, "head_yaw": 0.0, "head_roll": 0.0, "left_antenna": 0.0, "right_antenna": 0.0}
# Pose reward tolerance (rad) per joint regex while walking; running is 1.5x.
POSE_STD_WALKING = {".*_hip_yaw": 0.15, ".*_hip_roll": 0.15, ".*_hip_pitch": 0.3, ".*_knee": 0.35, ".*_ankle": 0.25, "neck_pitch|head_pitch|head_yaw|head_roll": 0.2, ".*_antenna": 0.3}
# Read by mjlab_core/task_check.py: held joints can't keep a biped upright.
BALANCE = "dynamic"


def get_spec() -> mujoco.MjSpec:
    spec = mjcf_prep.load_spec(XML)
    # onshape-to-robot marks every mesh as collision. In the crouched stand the
    # legs intersect the body, and that contact knocks the duck over. The
    # Playground training model only collides the foot meshes.
    feet = set(FEET.values())
    for body in spec.bodies:
        if body.name in feet:
            continue
        for geom in body.geoms:
            geom.contype = 0
            geom.conaffinity = 0
    return mjcf_prep.prepare_biped(spec, feet=FEET, base_body=BASE_BODY, imu_site=IMU_SITE)


def _actuator(group):
    stiffness, damping = mjcf_prep.pd_gains(group["armature"], NATURAL_HZ)
    return BuiltinPositionActuatorCfg(
        target_names_expr=tuple(group["joints"]), stiffness=stiffness, damping=damping,
        effort_limit=group["effort_limit"], armature=group["armature"],
    )


ACTUATORS = tuple(_actuator(g) for g in ACTUATOR_GROUPS)
ARTICULATION = EntityArticulationInfoCfg(actuators=ACTUATORS, soft_joint_pos_limit_factor=0.9)

_spec = get_spec()
FOOT_GEOMS = tuple(n for foot, body in FEET.items() for n in mjcf_prep.collision_geoms(_spec, (body,)))
INIT_HEIGHT = mjcf_prep.standing_height(_spec, DEFAULT_POSE, FOOT_GEOMS)
del _spec

INIT_STATE = EntityCfg.InitialStateCfg(
    pos=(0.0, 0.0, INIT_HEIGHT), joint_pos=DEFAULT_POSE, joint_vel={".*": 0.0},
)

FOOT_REGEX = "^(" + "|".join(FEET) + r")\d+_collision$"
_collision_regex = r".*_collision\d*"

# All collisions on, self collisions included; feet get condim 3 and friction.
FULL_COLLISION = CollisionCfg(
    geom_names_expr=(_collision_regex,),
    contype=1,
    conaffinity=1,
    condim={FOOT_REGEX: 3, _collision_regex: 1},
    priority={FOOT_REGEX: 1, ".*": 0},
    friction={FOOT_REGEX: (0.6,)},
)


def get_robot_cfg() -> EntityCfg:
    """A fresh EntityCfg each call, so task configs can't share mutations."""
    return EntityCfg(init_state=INIT_STATE, collisions=(FULL_COLLISION,), spec_fn=get_spec,
                     articulation=ARTICULATION)


ACTION_SCALE: dict[str, float] = {}
for _a in ACTUATORS:
    for _name in _a.target_names_expr:
        ACTION_SCALE[_name] = 0.25 * _a.effort_limit / _a.stiffness
