# GKE multi-user platform plan

**Status (2026-12-08):** Design plus a Phase 1 slice on Compose. Phase 0 is
partly done and still open. Phase 1 code is in the dashboard and the host
agent, behind `AUTH_ENABLED`. The Phase 1 boxes stay open until sign-in with
a second factor is the path into the lab.

The product model is three access levels, specified in
[site-levels-requirements.md](site-levels-requirements.md). The walkthrough
is [site-levels/index.html](site-levels/index.html). Level 1 is the Robot Bazaar,
public, with no login: workshops of stations, one robot to a station. Level 2 is the signed-in lab, one sandbox per user,
and is the I make friends lab. Level 0 is god mode, held by the owner alone.

**Prerequisite:** finish the JetRacer Unity → mjlab port
([jetracer-mjlab-parity-plan.md](jetracer-mjlab-parity-plan.md)) before public
GPU signup (Phase 3). W-course mjlab TRAIN already runs without Unity clients
(31→2, analytic gates, flagship rewards, 1000-iter TRAIN + EVAL). Still open
there: off-policy short matrix and the port/keep decision, Unity ONNX deploy
path, oval/home goal metrics, `reward_specs`. Those gate “Unity out of the
TRAIN critical path” and Phase 3 GPU billing assumptions. Phase 1 below can
start on Compose while that remainder is open.

Sibling docs: [shared-mongodb-plan.md](shared-mongodb-plan.md),
[self-improvement-loop-plan.md](self-improvement-loop-plan.md),
[operations.md](operations.md), MCP HTTP notes in
[`../mcp/console/README.md`](../mcp/console/README.md).

---

## Goal

Deploy the site so that:

1. **Level 1** is public. A visitor needs no account to walk the Robot Bazaar,
   open someone’s workshop, stand in a station, star a robot, drive a published policy, read
   a build log and its kit listing, and read leaderboards.
2. **Level 2** is the lab. Sign-in uses a standard provider and requires
   multi-factor authentication. The member works only on their own robots,
   gyms, designs, curricula, accessories, and jobs. GPU hours require a card
   on file. This is the I make friends lab, tenant-scoped.
3. **Level 0 (god mode)** can change the Robot Bazaar, any member’s workshop, and
   the cluster. One account holds it: the owner. The public sign-in form has
   no path to it.
4. **GPU spend is bounded.** Hours are prepaid. A job estimates, reserves,
   and stops at zero.

---

## Target surfaces

| Surface | Level | Who | Exposure | Capabilities |
|---|---|---|---|---|
| **Robot Bazaar** | 1 | anyone | Public HTTPS, no session | Published workshops, stations, robots, clips, gyms, leaderboards, stars, ephemeral play of a published policy, merchandise. No writes into a member’s lab and no GPU training |
| **Lab** | 2 | signed-in member, MFA | Public HTTPS, session | The I make friends lab, filtered to that user: roster, gyms, rewards, curricula, imports, accessories, SMART-E proposals, GPU jobs against their own hours |
| **God mode** | 0 | the owner, one account | Private ingress or **IAP-only**, step-up MFA | Any workshop or station, any sandbox, queue, host tools, SMART-E with `edit_file` / `run_command`, billing overrides |
| **GPU workers** | system | system | GKE GPU node pools | mjlab/PPO (and any ported car algorithms) Jobs; scale to zero; bill the member who queued the job |
| **Gym / control plane** (if still needed) | system | system | Peered VM(s), not public | Windows Unity gyms, god SMART-E bastion; optional after mjlab parity |

Identity: GitHub is the first Level 2 provider; the account must have
multi-factor authentication on. Google **Identity Platform** (or equivalent
OIDC, TOTP / WebAuthn) follows. Prefer **Cloud IAP** in front of god-mode.
TLS via GKE Gateway/Ingress + Google-managed certificates (or cert-manager).

Never expose Mongo, raw MCP, or the god agent port to the public internet.

---

## Security baseline

1. **TLS** on all external HTTP; private networking for data plane.
2. **Level 1 is anonymous and read-only toward other people.** Published
   objects are world-readable. Stars and ephemeral play sessions are the
   anonymous writes. Training, design edits, purchases, and publishing
   require a Level 2 session. CSRF stays on cookie-authenticated mutations.
3. **MFA** for every Level 2 sign-in (GitHub’s account flag first, then
   OIDC `amr` / WebAuthn). **Step-up MFA** for Level 0 and for billing
   mutations.
4. **RBAC in the API** (UI flags are not enough):
   - anonymous — published reads, star, ephemeral play
   - `user` — that user’s sandbox only, paid GPU jobs, publish, open PRs
   - `god` — one configured account, the owner: cross-tenant write, self-edit, host tools, impersonation, refunds. This claim is not granted to any other user.
5. **Tenant isolation** — `user_id` on jobs, models, designs, proposals,
   accessories, and orders. Level 2 queries filter on the session user.
   A published flag is what Level 1 can see. No shared scratch across
   members. `org_id` stays available for a later shared shop; it does not
   widen Level 2 write access.
6. **SMART-E policy split**
   - God: today’s bridge (repo write + `run_command`) on bastion / IAP.
   - Users: propose tools only (`create_pull_request`, skill/robot scaffold →
     branch), never `edit_file` / `run_command` on production trees.
7. **Secrets** — Google Secret Manager + Workload Identity; no `.env` in images.
8. **Audit log** — tool calls, PR opens, GPU-seconds, admin overrides.

---

## Product split

Detail, journeys, and the extra Level 2 proposals are in
[site-levels-requirements.md](site-levels-requirements.md).

### Level 1 — the Robot Bazaar

A public front door. It feels occupied: workshops along the Robot Bazaar, a robot in
each station, new machines on offer. A visitor opens a workshop, watches the clip
on a station, stars the robot, and drives its published policy. The same floor is a catalog:
video demonstrations, 3D models, reward designs, curricula, gyms,
experiment recipes, skills, weakness maps, and the rest in the
requirements. Stars and fork counts are public. Forking copies the asset
into the visitor’s lab after they sign in. Scores land on leaderboards so the
next visitor can try to beat them. Beating a score is that same fork, then
a training job of their own. The visitor does not edit the owner’s roster,
reward, or queue.

### Level 2 — the lab

The I make friends lab, scoped to the signed-in user: home, runs, models, compare,
curricula, design, insights, and SMART-E. Publishing is how a private run
fills a station in that member’s workshop on the Robot Bazaar, or a leaderboard row. The lab control is a
Draft or Published chip with Publish, Unpublish, and View on the Robot Bazaar.
A skill, imported robot, or SMART-E change leaves the sandbox as a pull
request on a branch. Merge is review or Level 0. The request does not
fill a station and does not write `main`. GPU jobs draw that user’s
prepaid hours. Future counters on this same sandbox: cosmetic and physics
accessories, a card on file, a prebuilt-robot order after a sim gate, a
third-party print job, and a sim-to-real checklist once the hardware is
paired.

- **Keep:** runs, models, designs, curricula, import/skill wizards, compare,
  media, SMART-E chat with **propose/PR tools**.
- **Block:** live repo self-edit, `run_command`, `restart_services` on shared
  infra, Unity client control on shared hosts, raw DB, apply-to-prod without
  a PR, and any write whose `user_id` is not the session user.

### Level 0 — god mode

Current lab plus the full agent tool set, bazaar moderation, cross-tenant
edit, and cluster/GPU admin. One owner account. Separate hostname or `/ops` behind IAP.

### Contributions (regular users)

Wizard → git branch → CI (`check_task` / `check_robot` / skill bench) → pull
request → human and/or JUDG-E → merge → deploy. Aligns with
[self-improvement-loop-plan.md](self-improvement-loop-plan.md); **PR is
mandatory** for non-god writers.

---

## GKE layout

- **Cluster:** regional GKE; node pools `system` (CPU), `gpu-*` (on-demand +
  spot). Windows pool only if Unity TRAIN remains after parity.
- **In cluster:** dashboard, MCP (streamable HTTP + OIDC/token — see
  `mcp/console`), per-robot workers, curriculum + experiment engines.
- **Data:** prefer **Atlas** (or Cloud Memorystore patterns from
  [shared-mongodb-plan.md](shared-mongodb-plan.md)); not a casual in-cluster
  Mongo for multi-tenant prod.
- **Jobs:** create GPU pod → train → export/artifacts → delete pod; annotate
  **billable GPU-seconds**.
- **Unity:** after [jetracer-mjlab-parity-plan.md](jetracer-mjlab-parity-plan.md),
  default car **TRAIN** does not need Unity clients. Unity gyms are **kept**
  for policy deploy, games, and interactive experiences (mjlab ONNX → Unity);
  those run on a secured peered VM / event host, not on the public User Lab
  TRAIN path.

---

## Stage 2 — paid GPU access

- **Stripe** (or GCP Marketplace): per-org **credits ledger**.
- Meter GPU-seconds (+ optional storage/egress).
- Pre-job: estimate → reserve → run → settle; hard stop at zero.
- Quotas: concurrent GPUs, max hours/job, robot allowlist.
- God-mode: comps, refunds, cap overrides (audit + step-up MFA).

Do not launch public GPU signup until mjlab car TRAIN is the default path and
metering is correct on mjlab workers.

---

## Delivery phases

### Phase 0 — Prerequisite (in progress)

- [ ] Complete [jetracer-mjlab-parity-plan.md](jetracer-mjlab-parity-plan.md).
      Done on the W-course path: 31→2 contract, FBX gym + Goal-N gates,
      `speed-focused-progress` / `goal-count-speed-v4` /
      `wcourse-fastest-lap-goals`, EVAL / EXPORT / VIDEO. Still open: oval/home
      goals, crash/goal unit tests, `reward_specs`, curriculum gate metrics,
      multi-seed experiments.
- [ ] Record off-policy / demo decision in that doc after the short
      validation matrix (SAC, AWAC+capped demos, RLPD, JSRL) is green.
      JSRL units are green; SAC, AWAC keep-cap, and RLPD smokes are not.
- [ ] Unity no longer required for default car TRAIN; Unity gym deploy /
      games path retained (see parity plan “Keep Unity”). mjlab TRAIN works
      today; default-robot switch and the Unity ONNX runtime are not done.

### Phase 1 — Auth boundary (can start on Compose)

- [ ] OIDC login + MFA.
- [ ] Role claims; API guards on mutating routes.
- [ ] Feature-flagged UI (god vs user).
- [ ] User agent tool policy (propose/PR only).

### Phase 2 — Multi-tenant data + GKE lift

- [ ] `org_id` / `user_id` on core collections; migration + indexes.
- [ ] Deploy dashboard + workers + Atlas to GKE; TLS ingress.
- [ ] God-mode on IAP / private ingress; bastion for self-edit agent.
- [ ] Contribution PR pipeline (skills + robots) with CI gates.

### Phase 2b — The Robot Bazaar (Level 1)

Depends on Phase 2 tenant filters. Until `user_id` is on every object, the
Robot Bazaar must not ship.

- [ ] Published workshops, stations, clips, gyms, and leaderboard rows readable with no session.
- [ ] Star, and an ephemeral play session of a published policy that cannot enqueue a train.
- [ ] Merchandise listings for new robots. Orders themselves are Level 2.
- [ ] Drafts and other members’ sandboxes stay invisible.

### Phase 3 — GPU product

- [ ] On-demand GPU Job scheduler + scale-to-zero.
- [ ] Card on file, prepaid hours, Stripe, quotas. A Level 2 job refuses to start with no card or no hours.
- [ ] Public Level 2 signup (invite-only first). Level 1 stays open without an account.

### Phase 4 — Harden

- [ ] WAF / abuse limits, backups, restore drill.
- [ ] Audit export; break-glass runbook.
- [ ] Optional: remove `roboracer` TRAIN worker entirely (Unity gyms for
      games / interactive deploy stay).

---

## Honest constraints

- Full “self-edit production” for every user is incompatible with a shared
  cloud Lab; god-mode stays isolated.
- Car/Unity was the expensive special case; **mjlab-on-GKE-GPU** is the
  scalable paid product — hence Phase 0.
- Level 1 is a new public surface. Level 2 reuses the lab. The API, not the skin, decides which writes are allowed.

---

## Immediate next step

Phase 0 leftovers stay in the parity plan (off-policy matrix, then Unity ONNX
runtime). The Phase 1 slice is in the tree with the flag off: OIDC login +
MFA check, role claims with API guards, a god-vs-user shell, and a user agent
that can open a pull request but cannot `edit_file` or `run_command` on the
production tree. Turning it on needs `AUTH_OIDC_ISSUER`, client id and secret,
redirect URI, `AUTH_SESSION_SECRET`, `AUTH_GOD_EMAILS`, and
`AUTH_SERVICE_TOKEN` for the MCP console.
