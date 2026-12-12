# Sentis home-track scene (2026-12-07)

Run of `deploy_sentis_scene` for `real2sim-home-track-mujoco`. Editor step log:
`unity6.6/Logs/sentis-scene-steps.log`. Procedure going forward:
`skills/deploy-sentis-gym/SKILL.md`.

1. Closed the Unity editor that had `unity6.6` open (`Temp/UnityLockfile` was held).
2. Selected model `6b1472cd87ef29dd98913fdc`, task `Mjlab-Real2SimFences-Flat-JetRacer`, checkpoint `policy_29.onnx` (199556 bytes). `obs` `[1, 31]`, `actions` `[1, 2]`. An older Real2Sim export is 34-wide and was not used.
3. Copied that file to `unity6.6/Assets/StreamingAssets/policy.onnx`. Wrote `policy.source.txt`. `minReverseWheelVel` is -10 (home track, not the W-course floor of 6).
4. Batchmode `BuildSentisScene.Run`:
   - Opened `Assets/Scenes/real2sim-home-track-mujoco.unity` and saved a copy to `Assets/Scenes/real2sim-home-track-mujoco-sentis.unity`. The source file was not modified and still has `RosNode`.
   - Deleted `RosNode` / `SimController` on the copy (1 object).
   - Added `SentisCarDriver` on `JetRacerMuJoCoCar`.
   - Wrote `unity6.6/Assets/StreamingAssets/policy.sentis` (200324 bytes) for a player build.
   - Bound in the editor: input `obs` `[1x31]` to output `actions` `[1x2]`. Zero observation produced `0.9753932, -1.485088`.
5. `RosBootstrap` skips `ROSConnection` when the scene name ends with `-sentis` (or the player is launched with `--no-ros`).

Play `real2sim-home-track-mujoco-sentis` in the editor. This run did not build a gym exe. Rays in the player are Unity physics rays from `laser_link`, in the order in `docs/jetracer-onnx-contract.md`.
