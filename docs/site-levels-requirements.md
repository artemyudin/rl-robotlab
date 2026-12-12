# Site levels — requirements

**Status (2026-12-09):** Product requirements for **I make friends**. Engineering
phases stay in [gke-multiuser-platform-plan.md](gke-multiuser-platform-plan.md).
The walkthrough is [site-levels/index.html](site-levels/index.html).

Level 1 is the Robot Bazaar, the public floor. Level 2 is the lab.
Level 0 is god mode, and the owner is the only person who holds it.

The Robot Bazaar is a line of workshops. A **Workshop** is one member’s place. A workshop is a row of **Stations**. A **Station** holds one **Robot**. That robot has a **Locker** for skins, armor, and physics parts. Under the locker sits the member’s **Shelf**: the paired robots and parts they already own. The lab already exposes that roster as `GET /api/v1/hangar`. On the Robot Bazaar, that workshop is what a visitor walks, and each published robot occupies a station.

---

## Actors

| Actor | Level | How they arrive |
|---|---|---|
| Visitor | 1 | Opens the site. No account. |
| Member | 2 | Signs in with a standard provider and two-factor authentication. Lands in their own sandbox. |
| God | 0 | The owner, through a separate admin gate (IAP or step-up). One account. The public sign-in form has no path here. |

Collaboration on Level 1 is visiting, starring, driving a published policy, and trying to beat a public score. The attempt that spends GPU time, changes a reward, or saves a roster happens in the member’s own Level 2 sandbox. The lab stays one member’s. Other people can append to a published build log and leave feedback on it. They do not receive that member’s queue, reward, or hours.

---

## Level 1 — the Robot Bazaar

No login. The Robot Bazaar should feel occupied: several workshops at once, robots mid-behavior in their stations, fresh machines on offer, and workshops members have arranged (or that the site generated from a member’s published runs).

A workshop is one member’s row of stations. Each station holds one robot, and with it the published behavior, gym, and clips for that robot. Visitors walk any published workshop. An empty station and an unpublished robot stay in Level 2.

### What a visitor can do

1. Land on the Robot Bazaar and see live stations. Each station shows one robot, with the owner’s workshop, a star count, and a fork count.
2. Open a workshop and walk its stations: the robots, and the behaviors, gyms, clips, and other assets published with them.
3. Star a robot, a clip, a workshop, a behavior, or any other published asset.
4. Watch video of a published run. Clips already produced by training (the progress reels under `docs/images/progress/`) play on the station.
5. Enter an interactive experience and control the robot: drive the car, pose the quadruped, trigger a published behavior. The session is ephemeral. It uses a published policy. It does not enqueue training, edit the owner’s reward, or write into the owner’s queue.
6. Read leaderboards for a gym, a behavior, and a robot class. A visitor can attempt a published course. A score from an ephemeral session can post to the public board under a guest label. Saving that attempt as a training run requires Level 2.
7. Read a station’s build log and the listing linked beside it. The log is the story of the robot. The listing is the buy: the exact bill of materials, a prebuilt machine, a print, or premium instructions. One click starts checkout. The card and the order are Level 2.
8. Watch a contest: the theme, the stations members submitted, and the winner gallery when it closes. Submitting a station is Level 2.
9. Follow a path into Level 2 when they want their own workshop, a fork of someone else’s robot, a GPU job, or a kit. The Robot Bazaar stays open if they decline. A signed-in member can also filter that floor to accessories and printables that fit the robots and parts already on their shelf.

### Floor rules

- Several workshops are visible at once, and a workshop shows more than one station. A single hero robot is a slide, not the Robot Bazaar.
- New robots and popular workshops are both on the Robot Bazaar. Popularity is stars plus recent leaderboard movement.
- A workshop with nothing published yet can still appear from what is already public: the member’s latest public clip, best public score, and robot, arranged by the site into a station.
- Interactive play runs a published checkpoint. Visitors share the experience, not the owner’s sandbox.
- The social loop is the one in Tiny Zoo and Game of War: visit, then one-up. On the Robot Bazaar the visit is a workshop. The one-up is Level 2.

### The catalog compounds

Every published asset is crowd-sourced. A member makes it in their sandbox, hits Publish, and anyone can star it or fork a copy into their own lab. The original stays the owner’s. The fork is a new `user_id`. More members publish more assets, a new member starts from a library instead of an empty workshop, and what they publish makes the library larger. That is the reason to join and the reason to stay.

Fork count sits next to the star count. A reward used by forty other jobs outranks a reward that was only stared at.

| Asset | What people contribute | Why the next member stays |
|---|---|---|
| Video demonstrations | Teleop, policy rollouts, and recordings from a paired robot, playable in the browser on that station | The next imitation run, including a printed arm or a humanoid, starts from footage and a policy that already moved |
| 3D models | Robot bodies, props, arena meshes, accessory shells | A gym or a locker can be assembled without modeling the body |
| Reward designs | Tuned reward specs from the design page | A reward that already stands, walks, or laps beats a thousand iterations of falling over |
| Curricula | Staged plans and the gates between them | A new robot has a path on day one: stand, walk, then rough ground |
| Gyms and terrains | Courses, obstacles, goal layouts | A shared course is what makes a leaderboard, and every later car can run it |
| Behaviors | Checkpoints that already move | The floor looks occupied, and fine-tuning starts from a policy that works |
| Experiment designs | Algorithm, demo mix, seeds, the recipe around a reward | A recipe that learned is forked together with the reward it used |
| Skills | Repeatable procedures: import, reward lint, sim-to-real gap | SMART-E can recommend a procedure someone has already run |
| Weakness maps | Crash cells, slow cells, and the start-gate weights they imply | The next curriculum spends its budget on the gates that already fail |
| Observation contracts | Sensor layouts, camera mounts, the vector a policy expects | A demonstration recorded on one unit can train the next unit of that robot |
| Sim-to-real notes | Ranked gaps and the bridge or sim fix that closed them | The second owner of that hardware starts closer to the real robot |
| Accessory and prop packs | Skins, hats, armor, and physics parts, each marked with the robot and the parts it fits | A member’s shelf can show the mods they can build, and a physics pack is a new robot variant others can fork |
| Printable parts and BOMs | Meshes, the supplier settings that printed them, and the standard motors, bearings, and boards they depend on | The next person buys that exact bill in one click, or prints the shell and supplies the parts they already own |
| Eval suites | The gates and metrics a board uses | Scores compare across members, so one-upping is a real claim |
| Failure reels | Crashes and near-misses, not only the clean progress clip | Visitors trust the station, and members mine the hard cases for the next reward |

Publish puts an asset on this table. A pull request is only for a change to the shared platform itself, such as a robot on the official import list or a skill in the repo. A reward, a demonstration, or a curriculum that other people fork does not need a merge to `main`.

### Designs, logs, and kits

The reference for this loop is MakerWorld’s Maker’s Supply, Printables’ clubs and contests, a Hackaday.io build log beside a Tindie listing, Rebrickable’s “what can I make with what I own,” LeRobot’s shared real-robot behavior, and Instructables’ themed contests. On the Robot Bazaar those are a station, a build log, a listing, a shelf, a club, and a contest.

- **The log and the listing are two objects on one station.** The build log is the documentation: updates, which print, which motor, what the robot did, and feedback. The listing is the commerce: a standardized bill of materials, a prebuilt machine, a supplier print, or premium instructions. Each one links to the other. An order writes the buyer’s order row. A log update writes the log.
- **The bill is specific.** A printable or an accessory names the motors, bearings, and boards it depends on, in the same units every listing uses. One click buys that bill. A member with a printer supplies the parts they already own and queues only the missing lines. A member who wants the whole robot orders the prebuilt machine those experiments used.
- **The shelf is what they already have.** In the lab, a member catalogs paired robots and owned parts. On the Robot Bazaar that shelf filters accessories, mods, and printables to “fits my robot” and shows which lines of the bill they already hold.
- **The station shows the real behavior.** It plays a teleoperation recording, a trained policy in the browser, or a clip from the paired machine. Those recordings and policies are catalog assets. Forking one starts the next member from footage that already worked, including on a printed arm or a humanoid.
- **Contests keep a theme on the floor.** The owner opens a contest for a robot class, a gym, or a parts constraint. Members submit a published station. Level 1 shows the entries, and when judging closes, the winner gallery.
- **A club is a paid layer on a workshop.** Subscribers, on the card already on file, receive that member’s new build logs, premium instructions, and contest entry. The workshop itself stays on the Robot Bazaar.

### Level 1 is not

Training, reward edits, curriculum edits, imports, accessory authoring, GPU spend, card capture, hardware checkout, and SMART-E. Those are Level 2. Taking down a station, editing someone else’s workshop, and cluster controls are Level 0.

---

## Level 2 — the lab

Sign-in uses standard providers. GitHub is the first. The GitHub account must have two-factor authentication turned on (`two_factor_authentication` on the authenticated user). Later providers use an OIDC multi-factor claim (`amr`, a multi-factor `acr`, or WebAuthn). A password alone never opens the lab.

The lab is the signed-in I make friends workspace, filtered to that member:

| Today’s page | Level 2 job |
|---|---|
| Home | Their workshop: running jobs, recent runs, the roster they are curating |
| Runs, launch, run detail | Their queue only. GPU jobs debit their hours |
| Models and leaderboard | Their models. Public rows are readable; they publish a row, they do not rewrite someone else’s |
| Compare | Their checkpoints, plus published baselines as read-only |
| Curricula | Their curricula |
| Design | Their gyms, reward designs, experiment designs, demos |
| Insights | Weakness maps of their runs (the crash map is the existing view) |
| Lab | SMART-E, proposing experiments inside this sandbox |
| System | Hidden. Host, Unity fleet, and cluster controls are Level 0 |

Writes carry `user_id` from the session. A request whose target belongs to someone else is rejected. Publishing sets a flag Level 1 can see. Unpublishing takes the object off the Robot Bazaar and leaves the member’s copy in place. A published robot occupies a station in that member’s workshop.

### In the sandbox

1. **Workshop.** Add, hide, and order robots into stations. The published stations are that member’s workshop on the Robot Bazaar.
2. **Gyms.** Build and version courses. A published gym is what visitors drive.
3. **Reward designs and experiment designs.** Author, lint, and attach to their jobs.
4. **Curricula.** Stage plans gated on their own evals.
5. **Imports.** Bring in a robot that has a MuJoCo model. The import lands in this sandbox. Promoting it onto the shared platform catalog is a pull request, as in the self-improvement plan, or a Level 0 action.
6. **Behaviors.** Train, evaluate, and name a policy. Publish the ones that should play in that robot’s station.
7. **Locker.** Hats, armor, weapons, skins on that robot, in the same spirit as a Fortnite locker.
   - A **cosmetic** changes the look and leaves the observation, reward, and dynamics alone. It can sit on a published robot immediately.
   - A **physics** part changes mass, collision, or the action contract. Saving it forks the robot manifest and marks existing policies stale until the member retrains.
8. **SMART-E.** Recommends the next experiment for this member’s skills, rewards, and curricula. The member approves. The agent proposes a branch or a design change in this sandbox. It does not edit the production tree or another member’s lab. God-mode SMART-E keeps repo write and `run_command`.
9. **GPU hours.** A card on file, prepaid hours, in the same shape as Hugging Face billing. The launch screen shows an estimate. The job reserves hours, then settles actual GPU-seconds. At zero the job stops. Level 2 cannot start a GPU job with no card or no hours.
10. **Hardware.** After a policy clears a sim gate in MuJoCo or Unity, the member orders from the listing on that station: the exact bill of materials, the prebuilt robot those experiments used, or a supplier print for the lines they cannot make. Checkout uses the card already on file. Premium instructions on the same listing are a separate line.
11. **Shelf.** After the locker: they mark the robots they have paired and the parts they own. The shelf feeds which locker mods and printables they can build, and which lines of a bill are still missing on the Robot Bazaar.
12. **Build log.** On each published station they keep the log: updates, parts, and what the robot did. They can invite other members to append updates and to leave feedback. The queue, the reward, and the hours stay in this sandbox.
13. **Club.** They can price a club on their workshop. Subscribers receive new logs, premium instructions, and entry to contests that workshop hosts. Billing uses the card already on file.
14. **Contest entry.** They submit a published station to an open contest. The gallery on the Robot Bazaar is where the entry and, later, the award show up.
15. **Sim to real, once the robot is in hand.** Pair the unit. A skill measures the observation gap (speed, sideslip, lidar, camera) against the policy that was published from sim, ranks the gaps, and says which fixes belong on the robot bridge and which need a sim change and a retrain. The member runs that retrain in this sandbox. The paired robot’s recording can publish onto the same station.

### Further Level 2 features

These are proposed on top of the list above. They stay inside one member’s sandbox.

1. **Publishing controls.** On each of the member’s behaviors, gyms, clips, accessory loadouts, and the other catalog assets (demonstrations, 3D models, reward designs, curricula, experiment designs, skills, weakness maps, observation contracts, sim-to-real notes, printable parts, eval suites):
   - A status chip reads **Draft** (the default) or **Published**.
   - **Publish** sets the flag Level 1 can see. A robot takes a station in the member’s workshop on the Robot Bazaar. A reward, curriculum, demonstration, or model publishes with that station, where other members can star it and fork it.
   - **Unpublish** returns it to Draft and takes it off the Robot Bazaar. The sandbox copy stays. An empty station is no longer walked. Forks already taken stay in those other workshops.
   - **View on the Robot Bazaar** opens that station’s Level 1 page. It is available once the status is Published.
   - **Fork** on someone else’s published asset copies it into this sandbox under this member’s `user_id`.
2. **Pull requests.** On a skill, an imported robot, or a SMART-E change in this sandbox:
   - **Open pull request** puts the work on a branch. Status reads **Draft**, **Open**, **Merged**, or **Closed**.
   - CI runs the existing checks (`check_task`, `check_robot`, skill bench). A person or JUDG-E merges. Level 0 can merge without that wait.
   - The member does not write `main` and does not get `edit_file` or `run_command` on the production tree.
   - Opening a pull request does not publish to the Robot Bazaar. Publish stays the control that fills a station.
3. **Fork to beat.** From a Level 1 leaderboard row, “Train against this” copies the published gym, behavior, and reward into the member’s sandbox and opens launch. The copy is theirs. The original owner’s row is untouched.
4. **Challenge notice.** When a published score passes this member’s best on a gym they published, the lab shows it. They answer by forking, not by editing the challenger’s run.
5. **Demo capture in the gym.** A take recorded while they drive becomes a demo on their design page, eligible for their next job.
6. **Publish gate.** Publish on a behavior stays disabled until an eval exists on that gym. Drafts stay off the Robot Bazaar.
7. **Version history** on rewards, curricula, and accessory loadouts, so a bad publish can be rolled back to the previous public revision. Unpublish still uses the control above; history is how they restore an older public revision.
8. **Live hardware camera,** optional. Once a physical robot is paired, the same Publish control puts its camera on that robot’s station. Unpublish takes the camera off the Robot Bazaar.
9. **Hours ledger.** Every GPU job has an estimate, a reserve, a settlement, and a receipt. The member sees the balance before launch.
10. **Quota inside the account.** Concurrent GPUs, max hours per job, and which robots may train. Level 0 sets the ceiling. The member spends inside it.
11. **Private skill drafts.** A skill they are writing stays in the sandbox until they Publish it onto a station or open a pull request for the platform catalog. Stars and forks apply to the published revision.
12. **Loadout slots.** A published robot wears one cosmetic loadout. Physics parts are a separate, explicitly marked slot so a visitor can tell a skin from a changed robot. The loadout uses the same Draft / Published chip.

---

## Level 0 — god mode

God mode can change the Robot Bazaar, any member’s workshop, and the machines underneath. One account holds it: the owner. It is not granted to members, and the public sign-in form has no path to it.

God can:

- Open any workshop, station, draft, job, design, curriculum, accessory, order, and ledger.
- Edit or unpublish any of those, including another member’s.
- Feature or remove a station, a workshop, or a clip. Open a contest, close judging, and publish the winner gallery.
- Comp hours, refund, and raise or cut a member’s quota.
- Impersonate a member for support. The audit log records it.
- Restart services, control retained Unity hosts, read the database, and run SMART-E with `edit_file` and `run_command` on the production tree.
- Apply a change to the platform without the pull-request gate the member path uses.

Step-up multi-factor authentication sits in front of this surface. Billing mutations do too, even for god.

---

## Objects

| Object | Owner | Level 1 sees it when | Level 2 writes it |
|---|---|---|---|
| Robot Bazaar | the site | Always, for published stations | The owner arranges the floor. Members fill it by publishing |
| Workshop | member | The member has any published station, or the site built one from public clips | By publishing stations. The workshop is the row, not a second document to co-edit |
| Station | member | The robot in it is published | Open, order, hide, and publish the slot |
| Robot | member | It occupies a published station | Add, hide, reorder, import |
| Locker | member | The parent robot is published and the loadout is the public one | Author cosmetic or physics parts for that robot |
| Shelf | member | Never the inventory. A signed-in member sees the filter it produces | Mark owned robots and parts that feed the locker and kits |
| Behavior (policy) | member | Published, and an eval exists on its gym | Train, eval, name, publish |
| Gym | member | Published | Create, version, publish |
| Clip | member | Published | Produced by their jobs; they publish or hold it |
| Star | visitor or member | The count on the target | A visitor may star. Unstarring is the same person |
| Leaderboard row | the run’s owner, or guest | The gym or behavior is published | Member rows come from their evals. Guest rows come from ephemeral play |
| GPU ledger | member | Never | Card, balance, reservations, receipts |
| Build log | member | The station is published. Subscriber-only updates show a lock | Write updates. Invite others to append. Signed-in feedback lands here |
| Listing | member | The station is published | Bill of materials, prebuilt machine, supplier print, or premium instructions |
| Hardware order / print job | member | The listing is public. The order is not | Place against the card on file. A behavior listing waits for its sim gate |
| Contest | the owner | While it is open, and the winner gallery after judging | Members submit a published station. The owner opens and closes it |
| Club | member | The workshop is public. Subscriber logs show a lock to everyone else | Price, subscribers, which logs and instructions are included |
| Proposal (SMART-E) | member | Never | Approve inside their sandbox |

---

## Journeys

### Visitor one-ups a workshop

1. Land on the Robot Bazaar. Stations are already moving.
2. Open a popular workshop. Watch the clip on a station. Star the behavior.
3. Drive the published policy on that gym. The score posts as a guest.
4. Choose “Transfer it to your workshop.” The site asks for sign-in and two-factor authentication.
5. Level 2 opens on a copy of that robot’s gym and reward. The copy occupies a station in the new member’s workshop.
6. They put a card on file, buy hours, and launch. The job is theirs.
7. They publish the result. It takes a station in their workshop and a row on the leaderboard the visitor just left.

### Member fits out a robot and shows it

1. Sign in. Home is their workshop.
2. Import or pick a robot. Add a cosmetic loadout. A physics part, if they add one, marks policies stale.
3. Build or pick a gym. Attach a reward. SMART-E suggests a comparison; they approve one arm.
4. The run spends their hours. Insights shows where it fails.
5. They publish the behavior, the gym, and the loadout. The station on the Robot Bazaar updates. Visitors can drive the robot. The owner’s workshop is the one that changes.

### Visitor reads the log, then buys the kit

1. Open a station. The clip is the robot’s behavior: a teleop recording, a policy in the browser, or the paired machine.
2. Read the build log. The parts list sits beside it, linked to the listing.
3. One click is that bill: those motors, bearings, and the board, or the prebuilt machine, or the instructions.
4. Sign in to pay with the card on file. The order is theirs. The log stays the author’s.

### Member matches a mod to the shelf

1. Their shelf lists the robot they paired and the parts they marked owned.
2. The bazaar filter “fits what I have” shows accessories and printables they can make, and the lines still missing.
3. They fork the design into the lab, or buy the missing line of the bill.

### Member takes a policy off the screen

1. A published policy clears the sim gate the listing requires.
2. The listing offers the bill of materials, the prebuilt robot, or a print for the lines they cannot make.
3. They check out with the card on file.
4. When the hardware is paired, the sim-to-real skill ranks the observation gap and proposes bridge fixes or a retrain.
5. The retrain is another job in this sandbox. They choose whether the physical camera and the real-robot recording are public on that station.

### A contest puts a theme on the floor

1. The owner opens a theme: a robot class, a gym, or a parts constraint.
2. A member publishes a station into it. The build log and the listing travel with that station.
3. The Robot Bazaar shows the entries, then the awards.

### God moderates and repairs

1. The owner enters Level 0 through the admin gate. No other account has this path.
2. Unpublish a station, comp hours after a failed job, or open the member’s workshop and fix a stuck design.
3. For a platform change, use the full agent on the production tree.
4. The audit log has the actor, the target `user_id`, and the tool.

---

## First public slice

Ship Level 1 only after Level 2 writes are filtered by `user_id`.

The first Robot Bazaar can be honest about being thin:

- Floor of published clips and robots, using the media the lab already records.
- One member’s workshop, a row of stations, one robot in each.
- Star.
- One interactive gym playing a published policy, with a guest score.
- Leaderboard for that gym.
- Sign-in to Level 2, and a fork of that gym into the new sandbox.
- A listing beside a station. Checkout can wait for the card-on-file work in Phase 3.

Accessories, the parts shelf, build logs, one-click kits, clubs, contests, print routing, prebuilt checkout, and the paired-robot sim-to-real loop are Level 2 work after that slice. They sit on the same sandbox. They do not need a second account type.

---

## Acceptance

- A signed-out browser can open the Robot Bazaar, a workshop, a station, a clip, a build log, a listing, a contest gallery, a leaderboard, and an interactive session.
- That browser cannot open another member’s draft, queue, reward, ledger, or shelf.
- An ephemeral session does not create a TRAIN job.
- A Level 2 session’s list and get routes return only that `user_id`, plus published objects marked read-only.
- A Level 2 write aimed at a different `user_id` is rejected.
- GPU launch with no card or a zero balance is rejected.
- Sign-in with a provider account that has no two-factor authentication is rejected.
- Level 0 is one account, the owner’s. That account can read and write across `user_id`s. The public sign-in form has no path to it.
- SMART-E in Level 2 cannot call `edit_file` or `run_command` on the production tree.
- A Level 2 pull request is a branch. It does not land on `main` until review or a Level 0 merge, and it does not by itself set Published.
- Forking a published asset creates a copy owned by the forker. The source `user_id` and the source body stay as they were.
