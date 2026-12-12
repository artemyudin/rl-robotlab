# JetRacer mjlab ONNX contract

**Status (2026-12-06):** Frozen. This is the input and output a Unity gym
must match to run an mjlab-exported `policy.onnx`. It is **not** the
TensorFlow `donut_no_hint` SavedModel contract in
[tf-model-jetson-deployment-guide.md](tf-model-jetson-deployment-guide.md).
That policy takes raw meters in Unity enum order and emits a normalized
torque. This one takes a normalized ray vector in monotonic angle order,
with the observation normalizer inside the graph, and emits pre-scale
MuJoCo actions.

Sources: `rl_agent/jetracer/tasks/mdp.py` (`LIDAR_ANGLES_DEG`, `car_speed`,
`car_sideslip`, `lidar_scan`, action terms), `env_cfgs.py` (actor terms,
scales, 50 Hz), `constants.py`, `rl_cfg.py` (`obs_normalization=True`),
`rl_agent/jetracer_mujoco/sac_awac.py` (SAC/AWAC export),
`unity6.6/Assets/Scripts/MuJoCoCarDriver.cs` (`SetControls`).

---

## Graph

| | |
|---|---|
| dtype | float32 |
| input | one tensor, shape `[N, 31]` (batch `N` may be 1) |
| output | one tensor, shape `[N, 2]` |
| history | none. One vector per control step. Do not stack frames. |
| noise | none. Play / deploy uses the clean actor. Do not add the training noise. |
| normalizer | **inside the graph.** PPO (`rl_cfg.py`) and SAC/AWAC (`sac_awac.py`) both export `actor(normalizer(obs))`. Feed the raw 31-vector below. Do not z-score it again. |
| what is not an input | critic extras (`yaw_rate`, last action), goal index, pose |

SAC/AWAC names the tensors `obs` and `actions` (opset 17). The PPO exporter
is rsl_rl's `export_policy_to_onnx`; bind by shape (last dim 31 in, last dim
2 out), not by a hard-coded name.

Control rate in training is **50 Hz** (`decimation=4`, MuJoCo step 0.005 s).
Hold the last action between calls.

---

## Input `[N, 31]`

Concatenation order of the actor group: `speed`, `sideslip`, `lidar`.

| Index | Name | Value |
|---|---|---|
| 0 | `speed` | Body-frame forward speed, m/s. `root_link_lin_vel_b.x`. Not clipped. |
| 1 | `sideslip` | `atan2(vy, vx) / π` in `[-1, 1]`, body frame. **0** when planar speed `hypot(vx, vy) ≤ 0.05` m/s. `vx` is clamped to at least `1e-3` before `atan2`. |
| 2–30 | lidar | 29 rays, order below. Distance / **10 m**, clipped to `[0, 1]`. A miss (no hit, or a negative distance) is **1**. |

### Ray order (degrees, 0 = nose, + = right)

Monotonic left to right. This is `LIDAR_ANGLES_DEG`. It is **not** the Unity
`directions` enum order (that one swaps `-30` with `-60` and `+30` with `+60`).

```
-90, -60, -30,
-27.5, -25, -22.5, -20, -17.5, -15, -12.5, -10, -7.5, -5, -2.5,
0,
+2.5, +5, +7.5, +10, +12.5, +15, +17.5, +20, +22.5, +25, +27.5,
+30, +60, +90
```

Rays are cast from `laser_link`, yaw-aligned, in the body XY plane (`+X`
forward, `+Y` left). Offsets are zero: a ray, not a SphereCast. They ignore
the parent body and hit geom groups 0 and 4 (road / curb collision). Max
range is 10 m.

Copying the Jetson guide's ray list, or feeding Unity `Sphere.*` meters
unchanged, will not match this graph.

---

## Output `[N, 2]`

Pre-scale actions, the same numbers the env multiplies. Index 0 is throttle,
index 1 is steer.

| Index | MuJoCo meaning | Scale | Clip after scale |
|---|---|---|---|
| 0 | rear-wheel **velocity** target, both rear actuators | `× 50` rad/s (`MAX_WHEEL_VEL`) | `[-10, 50]` rad/s on home, oval, chicane. **`[6, 50]`** on W-course (`WCOURSE_MIN_WHEEL_VEL`) |
| 1 | front steering **position** target, both knuckles. **Positive is left.** | `× 0.2967` rad (`MAX_STEER_RAD`, 17°) | `[-0.2967, 0.2967]` rad |

`MuJoCoCarDriver.SetControls(steerInput, accelInput)` takes Unity convention
(`steerInput > 0` means right) and negates steer internally. To apply this
output:

```
SetControls(steerInput = -actions[1], accelInput = actions[0])
```

Then set `minReverseWheelVel` to the task clip (`-10`, or `6` for a W-course
policy). A W-course policy was never trained to stop or reverse.

---

## Not this contract

| | TF `donut_no_hint` (Jetson guide) | This ONNX |
|---|---|---|
| rays | Unity enum order; raw meters; SphereCast r=0.15 m, max 50–100 m | monotonic order; `/ 10` in `[0, 1]`; ray, max 10 m |
| normalizer | none | baked into the file |
| action 0 | normalized torque about `[0.05, 1]` | wheel rad/s command after `× 50` |
| action 1 | `+` = right, fraction of 17° | `+` = left, then `× 0.2967` rad |
