# JetRacer Unity → mjlab parity plan

**Status (2026-12-06):** In progress — ahead of the 12-05 banner. Obs/action/
crash **31→2** green; **W-course FBX gym** with analytic Goal-1..41 gates;
reward ports `speed-focused-progress`, `goal-count-speed-v4`,
`wcourse-fastest-lap-goals`; **1000-iter TRAIN** + EVAL on W-course
(`6b15108a…` mean_return ≈50, fall_rate ≈0, ONNX + clips). Still open:
oval/home goal markers, off-policy short matrix, Unity ONNX deploy path,
`reward_specs`, multi-seed experiments. Unity kept for games/interactive
after `roboracer` TRAIN deprecates.

**Prerequisite for** [gke-multiuser-platform-plan.md](gke-multiuser-platform-plan.md)
Phase 0.

Sibling docs: [sim2real.md](sim2real.md), [training.md](training.md),
[jetracer-onnx-contract.md](jetracer-onnx-contract.md),
[tf-model-jetson-deployment-guide.md](tf-model-jetson-deployment-guide.md),
[robot-ingestion-and-openbeni-plan.md](robot-ingestion-and-openbeni-plan.md),
[jetracer-deployment-plan.md](jetracer-deployment-plan.md).

---

## Goal

Reach **feature parity** (or deliberate, documented substitutes) so that:

1. Training, reward design, experiment design, curricula, eval, export, and
   clips for JetRacer run on **`engine: mjlab_rsl_rl`** without Unity clients.
2. Algorithms and data paths that matter for the car today either land in
   mjlab or have an explicit “won’t port / alternate” decision.
3. **Deprecate `roboracer` as the TRAIN robot** — Unity is no longer required
   for Lab training jobs — **without retiring Unity as a product surface.**

### Keep Unity after `roboracer` TRAIN is gone (product decision 2026-12-05)

Unity gyms stay first-class for:

- **Policy deploy** — load mjlab-exported ONNX **(31, 2)** into Unity MuJoCo
  gyms (same obs/action contract as Jetson / `donut_no_hint`).
- **Games / interactive experiences** — playable tracks, spectator views,
  multiplayer or event builds that embed the JetRacer.
- **Viz / ROS-TCP / demos** that need a rendered client, not a TRAIN worker.

So: **train in mjlab (`jetracer_mujoco`), ship policies into Unity + Jetson**.
The Unity player / gym packaging pipeline is retained; only the TF-Agents
`roboracer` job worker and “Unity clients required for TRAIN” path go away.

---

## Inventory (2026-12-05)

### Unity courses (`dashboard` `CAR_COURSES` / `collect_training_data`)

| course_type | Obs | Role |
|---|---|---|
| `donut` | 32-D vector (includes angle-to-goal) | Classic SAC; demos at 32-wide |
| `donut_no_hint` | **31-D** (speed, sideslip, 29 rays) | **Sim2real / Jetson deploy contract** |
| `donut_camera` | dict 31-D + 84×84 image | Camera / BC path |
| `donut_camera_no_rays` | dict 2-D + 84×84 | Ablation |
| `fly_donut` / `fly_donut_flow` | ~1314-D trace | Fly-brain; no flat demos |

Unity also runs **real2sim fence** gyms as gym binaries (not a separate
`course_type` in `CAR_COURSES`); observation still follows the selected
course pack.

### mjlab tasks (`rl_agent/jetracer/tasks/__init__.py`)

| task_id | Terrain | Notes |
|---|---|---|
| `Mjlab-Real2SimFences-Flat-JetRacer` | Home track from layout JSON | Default; maps to Unity real2sim fences |
| `Mjlab-TrackOval-Flat-JetRacer` | Procedural oval | Closest to “donut” geometry, not Unity donut goals |
| `Mjlab-TrackChicane-Flat-JetRacer` | Procedural chicane | Curriculum difficulty |
| `Mjlab-WCourse-Flat-JetRacer` | Textured `wcourse-gym.fbx` + Goal-1..41 | Analytic `goal_reached` / `goal_time_cost`; 8 reward terms |

**Course mapping (working):**

| Unity intent | mjlab task |
|---|---|
| real2sim fences home | `Mjlab-Real2SimFences-Flat-JetRacer` |
| donut / no_hint (oval lap) | `Mjlab-TrackOval-Flat-JetRacer` (geometry only; no Unity goal markers yet) |
| w-course / Goal-count | `Mjlab-WCourse-Flat-JetRacer` (FBX gym + analytic gates) |
| camera / fly | **Deferred** (see below) |

### Observations and actions

| | Unity `donut_no_hint` / Jetson | mjlab (after 2026-12-05 fix) |
|---|---|---|
| Actor obs | speed, sideslip, 29 lidar (Unity enum order, raw meters) | speed, sideslip, 29 lidar (monotonic angles, range/10). Contract: [jetracer-onnx-contract.md](jetracer-onnx-contract.md) |
| Critic | (same as actor in SAC) | + yaw_rate + last_action (privileged) |
| Actions | throttle, steer (2) | SharedDrive / SharedSteer → 2 |
| Steer limit | ±0.2967 rad (17°) | same |
| Drive scale | `maxWheelVel` 50 in Unity MuJoCo driver | `MAX_WHEEL_VEL` 50 (aligned) |

Prior bug: actor was **34-D** (extra yaw_rate + last_action). That broke
`deploy_shapes` vs Jetson. Fixed in `env_cfgs.py`, `robot.yaml`,
`jetracer_mujoco/worker.py`.

### Crash / terminate / goals (audit 2026-12-05)

| Signal | Unity MuJoCo | mjlab | Parity |
|---|---|---|---|
| Fence crash | `MuJoCoCarDriver` car↔fence contact | `wall_crash` via `illegal_contact` on `BODY_COLLISIONS` (chassis + laser) vs terrain | **Aligned** when Unity `wheelFenceContactCountsAsCrash=false` (now the default) |
| Wheel↔fence | Optional; was default **true** | Not counted (wheels excluded from wall_contact) | Fixed: Unity default flipped to **false** |
| Geometric out-of-track | — (contact-only) | `track_boundary` when lateral ≥ half_w − margin (~0.09–0.095 m) | **mjlab-extra** (kept; safer reset) |
| Flip / fall | `has_fallen` / `has_flipped` in course | `fell_over` (bad_orientation 60°) | Rough match |
| Stuck / step cap | course `is_stuck`, `has_too_many_steps` | `time_out` only (`episode_length_s`) | Acceptable for PPO v1 |
| Goal gates | `Real2SimCourse` / TrackGenerator `Goal-N` triggers; donut success reward | **W-course:** analytic plane-crossing `goal_reached` + `goal_time_cost` (Goal-1..41). Oval/home still dense `track_progress` only | **Partial** (W-course closed; oval/home open) |

**Decision:** mjlab body-only fence contact is the training contract. Unity
driver default now matches. Goal gates stay on the reward/metrics work
(section B / checklist A) rather than blocking obs/action close-out.

### Unity reward surface

Not a TERMS catalog — three monkey-patch hooks per course
(`rl_agent/reward_designs.py` + `environments/courses/*`):

- `reward_standard` / `_compute_standard_reward` (per-step; donut default **0**)
- `reward_success` / `_compute_success_reward` (goal; donut default time-scaled bonus)
- `reward_failure` / `_compute_failure_reward` (crash; donut default **0**)

Popular Lab designs reweight those (e.g. goal-count speed / `TIME_COST`).
State visible to designs: `course.goals_reached`, `steps_since_last_goal`, etc.

### mjlab reward terms (defaults on every JetRacer task)

| Term | Weight (base) | Function |
|---|---|---|
| `track_progress` | 2.0 | centerline tangent speed |
| `heading_alignment` | 0.4 | heading vs centerline |
| `centerline_offset` | −0.8 | lateral L2 |
| `wall_clearance` | −1.5 | near-wall lidar penalty |
| `action_rate_l2` | −0.05 | action smoothness |
| `termination_penalty` | −10 | crash / non-timeout terminate |

Catalog also exposes library helpers (`action_acc_l2`, `joint_*`, …) via
`jetracer_mujoco/reward_design.py` → `get_reward_term_catalog`.

**Partial:** W-course has `goal_reached` / `goal_time_cost` (catalog + task
defaults). Oval/home still dense centerline only — port oval Goal-N or keep
dense proxies there.

### Experiment design / algorithms

| | Unity `experiment_designs.py` | mjlab `jetracer_mujoco/experiment_design.py` |
|---|---|---|
| Algorithm | SAC family (TF-Agents) | PPO (rsl_rl) |
| Off-policy / demos | `bc_pretrain_steps`, `awac_*`, RLPD-style prefill, `jsrl_*` | — |
| Loop | `num_iterations`, collect/eval intervals, `env_discount` | `max_iterations`, `num_steps_per_env`, `num_envs` |
| Network | SAC actor/critic nets | `actor_hidden_dims`, `critic_hidden_dims`, `activation` |
| Env | limited | `episode_length_s` |

### Manifest flags

| Flag | `roboracer` (Unity) | `jetracer_mujoco` |
|---|---|---|
| demos | true | false |
| weakness_map | true | true (sector substitute may still be thin) |
| reward_specs | true | false |
| unity_clients | true | false |
| curriculum | false | true |
| export | false | onnx true |
| eval / video | true | true |

---

## What already exists

| Piece | Location | Notes |
|---|---|---|
| MJCF + tasks | `rl_agent/jetracer/tasks/` | PPO; home + oval + chicane + W-course |
| Worker plugin | `rl_agent/jetracer_mujoco/` | designs, evaluate, ONNX, clips |
| Manifest | `robots/jetracer_mujoco/robot.yaml` | curriculum on; deploy_shapes 31×2 all tasks |
| Analytic gates skill | `skills/analytic-gates/` | Unity Goal-N → mjlab plane crossing |
| Unity stack | `unity6.6` + `roboracer` | production SAC; host OOM risk |

---

## Parity checklist

### A. Environment and observations

- [x] **Observation pack** for deploy: actor **31-D** = `donut_no_hint` / Jetson
      (2026-12-05). Critic may keep extras.
- [x] **Action / limits** steer ±17°; drive scale 50 aligned with Unity MuJoCo.
- [ ] **Track / course catalog**: real2sim + W-course gated; oval/chicane
      exist without Unity Goal-N markers; donut-with-goals / hint-free lap
      eval metrics still to nail on oval.
- [x] **W-course in MuJoCo Warp**: `Mjlab-WCourse-Flat-JetRacer` from
      textured `wcourse-gym.fbx` (Gen_Road/Curbs/Grass + Goal-1..41);
      analytic gates; spawn on centerline with `spawn_yaw_rad`. Layout in
      `rl_agent/jetracer/tasks/assets/wcourse/`. 1000-iter TRAIN + EVAL green
      (`6b15108a…`, mean_return ≈50).
- [x] **Crash / fence audit** vs Unity MuJoCo driver — body-only contact is
      the contract; Unity default `wheelFenceContactCountsAsCrash=false`.
      Geometric `track_boundary` kept as mjlab-extra. W-course goal crossings
      via reward (not MuJoCo contacts).
- [ ] **Crash unit tests** (contact vs boundary) + goal-crossing regression
      (false-trigger on reset).
- [ ] **Domain randomization** knobs from Unity experiment designs as
      stage/env settings.

### B. Reward design

- [x] Term catalog: `goal_reached` / `goal_time_cost` on W-course (+ existing
      progress / clearance / crash terms). Oval/home still lack `goal_*`.
- [ ] `reward_specs: true` once specs round-trip.
- [x] Port **Speed-focused + 0.15\*Speed** → `speed-focused-progress`.
- [x] Port **Goal-count speed v4** → `goal-count-speed-v4` (`goal_reached` +
      `TIME_COST` 0.0073); `check_reward_design` finite on W-course.
- [x] Follow-on **`wcourse-fastest-lap-goals`** (rebalance after v4 train
      showed dense progress dominating sparse gates); 1000-iter TRAIN done.
- [ ] Port Progress-to-goal v2 (or document dense proxy).
- [ ] Short train / eval comparison vs Unity design intent (flagship metrics).
- [ ] `check_reward_design` on `speed-focused-progress` when convenient.

### C. Experiment design and RL variations

- [ ] Audit PPO experiment schema vs Design tab gaps.
- [ ] **Off-policy short validation suite** (required before deprecate/port
      decision) — see matrix below. Do **not** treat “PPO-only cloud” as
      closed until each family has a short green check.
- [ ] Car-specific curriculum gate metrics (goals/episode, crash rate, score).
- [ ] `create_experiment` multi-seed green on `jetracer_mujoco`.

#### Off-policy short validation matrix (`roboracer` / Unity path)

Short = unit or smoke that proves the wiring and a few train steps, **not**
a full 20–50k camera job. Run via `run_car_tests` / short TRAIN with tiny
`num_iterations` + known experiment design. Pass criteria: finishes, finite
losses, demos (where required) stay capped / sampled as configured, no
silent fall-back to plain SAC.

| Family | What “on” means (canonical knobs) | Short validation | Status |
|---|---|---|---|
| **SAC** | `awac_lambda=0`, `jsrl_stages=0`; optional demos off or FIFO prefill only (`demo_min_keep=0`) | Smoke: agent constructs, collect + train loop N≪1k steps, eval returns finite | **Needed** (baseline control) |
| **AWAC + capped demo replay** | `awac_lambda>0`, `demo_min_keep>0` (protected / capped demo table), demo iterator attached; typically `demo_sample_ratio` set | Unit/smoke: demo table size ≥ keep floor under online overwrite; AWAC actor term runs; no silent disable when demos missing | **Partial** (`vision/test_camera_train_demos.py` covers camera AWAC; vector + keep-cap assert still thin) |
| **RLPD** (Ball et al. 2023) | High prior mix: `demo_prefill_count` + `demo_min_keep` large, `demo_sample_ratio≈0.5`, usually `bc_pretrain_steps=0` (designs like *Camera RLPD-style No-BC*) | Smoke: batch mix ≈ configured ratio; no BC pretrain; train N steps finite; optional light AWAC if design uses it | **Needed** |
| **JSRL** | `jsrl_stages>0` + BC guide (`bc_pretrain_steps>0`); curriculum / gate knobs | Unit: `rl_agent/test_jsrl.py` (policy switch + curriculum). Short TRAIN / camera designs currently under test for end-to-end | **In progress** (units green; e2e camera JSRL jobs in flight) |

After the matrix is green, record the **port decision** in Deferred: keep
families on Unity TRAIN until mjlab has an off-policy runner, or port a
subset. JSRL may map to curriculum warm-start on PPO; SAC/AWAC/RLPD need
an explicit runner story if they leave `roboracer`.

### D. Lab product surface

- [ ] Manifest flags as features land (`reward_specs` still false).
- [x] EVAL / EXPORT / VIDEO + clips on `jetracer_mujoco` (W-course proven).
- [ ] Weakness map or sector-metric substitute (flag on; depth TBD).
- [ ] Leaderboard / compare for car mjlab models.
- [x] Short TRAIN + ONNX on real2sim + W-course (**31×2** deploy_shapes).
- [ ] `check_robot` green sweep across **all** tasks (oval/chicane smoke).

### E. Sim2real and deploy

- [x] **ONNX I/O contract** frozen in
      [jetracer-onnx-contract.md](jetracer-onnx-contract.md) (2026-12-06).
      Distinct from the TF `donut_no_hint` SavedModel.
- [ ] ONNX export validates **(31, 2)** against that contract; observation-gap
      skill against an mjlab policy.
- [x] **Split decision:** retire `roboracer` **TRAIN**; **keep** Unity gyms for
      policy deploy, games, and interactive experiences (2026-12-05).
- [ ] **Unity ONNX runtime path** for mjlab policies (load 31-D actor into
      MuJoCoCarDriver / inference bridge; gym release still packages Unity).
- [ ] Document how Lab “Play / Deploy to gym” picks Unity without claiming a
      `roboracer` TRAIN worker.

---

## Recommended sequence

1. ~~**Inventory**~~ → this section.
2. ~~**Obs/action/crash parity**~~ on real2sim fences — 31-D actor, drive 50,
   body-only fence crash aligned.
3. ~~**W-course + goal gates + flagship Goal-count / speed designs**~~ —
   FBX gym, analytic gates, 1000-iter TRAIN/EVAL.
4. **Finish A/B leftovers:** crash/goal unit tests; oval goal markers or
   explicit no-goal metrics; Progress-to-goal v2; `reward_specs`.
5. **Metrics + curriculum gates** for car-specific scores (goals/episode).
6. **Off-policy short validation matrix** (SAC, AWAC+capped demos, RLPD,
   JSRL) → then write the port/keep decision into Deferred.
7. **Unity ONNX runtime** for mjlab policies (games / interactive deploy).
8. **Default new car TRAIN → `jetracer_mujoco`**; keep Unity gym packaging.

---

## Done when

- Lab TRAIN on `jetracer_mujoco` with a non-trivial reward + experiment design,
  no Unity **clients required for TRAIN**, ONNX **(31, 2)**, short sim2real
  contract check.
- A mjlab-exported policy can run in a Unity gym build (games / interactive
  path) under the same 31-D contract.
- Deferred / Unity-runtime table below has no silent gaps.
- GKE plan Phase 0 checkbox checked.

---

## Deferred / Unity-runtime (not “delete Unity”)

| Feature | Decision | Notes |
|---|---|---|
| Unity gym player + MuJoCo car | **Keep** | Games, interactive, policy viz; not TRAIN |
| `roboracer` TF-Agents TRAIN worker | **Deprecate** after mjlab default | Clients no longer required for new TRAIN |
| `donut` 32-D (angle-to-goal) | **Do not port to Jetson path** | Sim/game-only hint; cloud/Jetson use 31-D |
| `donut_camera` / `donut_camera_no_rays` | **Defer** TRAIN on mjlab; Unity may still show cameras in games | Needs image obs + BC story if we train on it |
| `fly_donut` / `fly_donut_flow` | **Unity interactive / research** | Connectome stack; not GKE TRAIN v1 |
| SAC / AWAC / RLPD / JSRL | **Keep validating on Unity/`roboracer` until short matrix is green** | Short tests required for all four (JSRL units already; SAC / AWAC+capped replay / RLPD still needed). Then choose: (a) PPO cloud TRAIN + Unity keeps off-policy research TRAIN; (b) port subset to an mjlab off-policy runner. Do not silently drop AWAC/RLPD/JSRL. |
| Weakness map | **Defer** | Sector metrics substitute acceptable for v1 |
| Unity demo TFRecord corpus | **Keep for AWAC / RLPD / JSRL validation** | Needed by the short matrix and any long camera designs; not optional until those families have a non-demo substitute |
