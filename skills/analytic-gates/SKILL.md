---
name: analytic-gates
description: Ports Unity Goal-N race gates into an mjlab JetRacer track as visual-only geoms plus analytic plane-crossing reward terms (goal_reached / goal_time_cost), then verifies crossings stay finite and do not false-trigger on reset. Use when the user asks to add, port, wire or fix analytic gates, Unity Goal triggers, goal_reached, checkpoint sequence, or Goal-count rewards for a MuJoCo track.
---

# Analytic gates

Turns ordered Unity `Goal-N` triggers into mjlab gates: a `goals.json` layout,
visual-only road stripes, and signed-distance plane crossings in the reward —
the MuJoCo analogue of Unity's trigger + `reward_success`. Reference
implementation is W-course (`Mjlab-WCourse-Flat-JetRacer` on robot
`jetracer_mujoco`).

Key files: `rl_agent/jetracer/tasks/assets/wcourse/extract_goals.py`,
`rl_agent/jetracer/tasks/assets/wcourse/goals.json`,
`rl_agent/jetracer/tasks/track_terrain.py` (`WCourseTerrainCfg._add_goals`),
`rl_agent/jetracer/tasks/rewards.py` (`goal_reached`, `goal_time_cost`),
`rl_agent/jetracer/tasks/env_cfgs.py`, `rl_agent/jetracer/tasks/mdp.py`.
Verify with `get_gym`, `get_reward_term_catalog`, `lint_reward_design` and
`check_reward_design` (robot `jetracer_mujoco`). Weight tuning after wiring
belongs to `skills/design-reward`.

## Workflow

```
- [ ] 1. Pin the track, Goal source and intended reward terms
- [ ] 2. Extract or author ordered goals.json in SI + patch frame
- [ ] 3. Place visual-only gate geoms (contype=0)
- [ ] 4. Implement analytic crossing + episode reset seeding
- [ ] 5. Wire task rewards and the term catalog
- [ ] 6. Check: no false trigger on reset; finite; next_goal advances
```

**1. Pin the change.** Robot is `jetracer_mujoco`. Name the task
(`list_gyms` / `get_gym`, e.g. `Mjlab-WCourse-Flat-JetRacer`), the Unity scene
or hand layout that owns `Goal-1..N`, and the intended terms
(`goal_reached`, optionally `goal_time_cost`). Do not invent gate poses — extract
from the scene or ask.

**2. Write `goals.json`.** Reuse or fork
`rl_agent/jetracer/tasks/assets/wcourse/extract_goals.py` for Unity
`Goal-N` prefab instances. Required shape:

- `sim_units_per_meter`, `origin_shift_m` (must match the track centreline /
  spawn shift), `count`, `goals[]`
- each goal: `index` (1..N), `name`, `pos_local_m` `[x,y,z]`, `yaw` (rad),
  `half_width_m`

Sort by `index`. Convert Unity XYZ Y-up → MuJoCo XZY ÷ scale, then subtract
`origin_shift_m`. Prefer travel-to-next for the crossing normal over raw Unity
yaw when they disagree.

**3. Visual geoms only.** In the track terrain cfg (see
`WCourseTerrainCfg._add_goals`), add thin boxes across the road at each
`pos_local_m` with `contype=0` and `conaffinity=0`. Gate boxes must never
collide or terminate; curbs / walls stay the only solid contact. Keep half-width
≤ corridor half-width.

**4. Analytic crossing.** In `rl_agent/jetracer/tasks/rewards.py` (or a
shared helper the task imports):

- Cache world-frame gate points, travel normals and half-widths per terrain cell.
- Per env keep `_jetracer_next_goal`, `_jetracer_prev_goal_signed`,
  `_jetracer_goals_reached`, `_jetracer_steps_since_goal`.
- On `episode_length_buf == 0`, reset counters **and seed**
  `_jetracer_prev_goal_signed` from the current pose so the first step cannot
  false-trigger.
- Fire when `(prev > 0) & (signed <= 0) & (lat <= half_w)`; then advance
  `next_goal` with wrap. `goal_reached` returns the sparse 0/1; designs weight it.
- `goal_time_cost` returns a constant per-step cost (default weight 0) so a
  Goal-count speed design can set a negative weight.

**5. Wire.** Register both terms on the task in
`rl_agent/jetracer/tasks/env_cfgs.py`, export them from
`rl_agent/jetracer/tasks/mdp.py`, and confirm
`get_reward_term_catalog` / `get_gym` show them for `jetracer_mujoco`. Note the
terms in the track's `layout.json` when one exists. Leave weight tuning to
`design-reward` unless the user asked only for wiring.

**6. Check.** Prefer `check_reward_design` with a passthrough or tiny `TERMS`
on the gated task (`train_iterations` small, `train_envs` ≤ 1024):

- **zero / random actions: finite** — observations, total reward and both goal
  terms stay finite.
- **no false trigger on reset** — with the car at spawn, `goal_reached` mean
  stays ~0 on the first steps unless spawn sits past Goal-1's plane inside the
  half-width (then fix spawn or Goal-1).
- **advances** — a hand clip or debug log shows `next_goal` incrementing on a
  deliberate crossing; visuals appear in VIDEO without changing contacts.

Report: source scene / count, `goals.json` path, terms wired and weights, check
results, and any open frame/scale mismatch.

## Rules

- Gate geoms are visual only (`contype=0`); never use MuJoCo contacts or sites as
  the success signal — the reward owns crossing.
- Always seed previous signed distance on episode reset; unsigned distance or a
  zero seed will false-trigger.
- Keep Goal order = Unity index order; densified centreline from goals must
  follow the same sequence.
- Share `origin_shift_m` / SI scale with the track centreline; mixing Unity and
  SI frames is the usual silent miss.
- Do not edit designs a model has already trained on in place; create a new
  design for weight changes (`skills/design-reward`).
- Ask before queueing GPU work beyond a short `check_reward_design`.
- Benchmark cases are in `bench/`; changes to this skill or the W-course goal
  path should keep them passing.
