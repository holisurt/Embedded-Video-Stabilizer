# Day 3 Prototype V1 roll protocol

This release covers preflight, stationary gyro validation, camera orientation confirmation, provisional roll calibration, an independent evaluation recording and CPU offline comparison for cardboard Prototype V1. The operator owns physical work and the Technical Lead reviews each result before the next physical step. The software uses the Day 2++ IMU writer and the temporary-rig roll estimator and renderer. The historical 180° setting and old temporary-rig takes provide background evidence only.

Deploy using the [first operator handoff](../reports/handoff/D3-ROLL-001.md). Use the new deployment directory as the Pi working directory. Each hardware command requires the operator to enter `READY` in the foreground Pi terminal. Use a fresh directory for every run and keep the same firm camera/IMU mount and fan-off state across calibration and evaluation. A move or remount invalidates the orientation confirmation, fit and subsequent evaluation prerequisite. Use a new workset for that configuration.

## Commands

From the deployed Pi directory, set the following variables once for a workset. Use the same concrete `work` path across separate terminal sessions.

```bash
export PYTHONPATH=src EVS_I420_BACKEND=libyuv
work="outputs/day3-$(date -u +%Y%m%dT%H%M%SZ)"
python3 -u -m embedded_video_stabilizer.day3 preflight "$work/preflight"
```

Run each command independently after review of the preceding result. The trial rotation in the example is explicit. Enter the candidate chosen for this setup.

```bash
python3 -u -m embedded_video_stabilizer.day3 stationary "$work/stationary"
python3 -u -m embedded_video_stabilizer.day3 orientation --rotate 0 "$work/orientation"
python3 -u -m embedded_video_stabilizer.day3 confirm-orientation "$work/orientation" "$work/orientation-confirmed"
python3 -u -m embedded_video_stabilizer.day3 capture calibration "$work/calibration" \
  --stationary "$work/stationary" --orientation "$work/orientation-confirmed"
python3 -m embedded_video_stabilizer.day3 fit "$work/calibration" "$work/fit"
python3 -u -m embedded_video_stabilizer.day3 capture evaluation "$work/evaluation" \
  --stationary "$work/stationary" --orientation "$work/orientation-confirmed" --fit "$work/fit"
python3 -m embedded_video_stabilizer.day3 evaluate "$work/evaluation" "$work/fit" "$work/offline"
```

Inspect `orientation/orientation.png` with a local image viewer before confirmation. The command prompts for `UPRIGHT`. For an upside-down image the second candidate is `--rotate 180` with a separate fresh directory. Use that directory as the confirmation input only after inspecting its new image. The 540p capture supports 0° and 180°. Mark orientation BLOCKED for review if neither candidate is upright.

`fit` and `evaluate` run entirely offline. They can also run from the matching checkout on a trusted host with `PYTHONPATH=src` and complete local copies of the input run directories. Keep the fit directory intact when returning a host-computed fit to the Pi. No graphics desktop or Pi libraries are needed for offline analysis. The elapsed time depends on the host and scene. The offline review uses `offline/result/comparison.mp4` for side-by-side playback in a local video player.

| Experiment | Operator actions and terminal cues | Software gates and evidence |
| --- | --- | --- |
| D3-PREFLIGHT-001 | About 1–5 s. Keep still between `START_STATIONARY` and `CAPTURE_FINISHED`. | Pi 4 ARM64, device access, H.264 encoder inventory, ≥256 MiB free space, MPU6050 WHO_AM_I `0x68`, exactly 15 consecutive 540p30 camera observations with valid exposure, fixed crop and timestamp gaps ≤50 ms. See `preflight.json`, `frames.csv` and `throttling.txt` when available. |
| D3-BIAS-001 | About 2 s. Hold stationary during `BIAS_STATIONARY` through `CAPTURE_FINISHED`. | One-second warmup and 200 consecutive observations, every observed interval <10 ms. Per-axis gyro standard deviation ≤0.015 rad/s, gyro mean norm ≤0.35 rad/s, acceleration magnitude mean in [0.65, 1.35] g and std ≤0.08 g. See `imu.csv`, `stationary-window.json` and `bias.json` on PASS. |
| D3-ORIENTATION-001 | About 2 s. Keep still facing something with a clear top and bottom. Inspect the saved PNG and confirm only the upright candidate. | A complete 60-frame observation window. The final frame is saved with its original metadata. The separate operator confirmation binds the PNG and realized camera stream, crop and software rotation. See `orientation.png`, `frames.csv`, `orientation.json` and `orientation-confirmed.json`. |
| D3-ROLL-CAPTURE-001 | About 23 s of acquisition plus verification. Stay still at `BIAS_STATIONARY` and `START_STATIONARY`. At `BEGIN_GENTLE_ROLL` near second 4, roll back and forth about the optical axis, varying cadence and direction, with a static textured scene. At `STOP_MOTION` near second 16, remain still until `CAPTURE_FINISHED`. | Fresh startup bias passes again. Exactly 600 H.264 frames strictly decode at 960×540/30. Frame IDs and sensor sequences are consecutive, timestamps and crop are consistent, and no software queue drops occur. At least 70% of the frames have a continuous gyro section with enough padding for the complete offset search. See `capture.json`, `raw.mp4`, `frames.csv`, `imu.csv`, `cues.csv` and encoder logs. |
| D3-ROLL-FIT-001 | Offline visual tracking and fitting. | Dominant axis energy ≥80%, projected peak gyro rate ≥4°/s, valid visual pairs ≥75%, visual-rate std ≥2°/s. The ±200 ms search uses 1 ms steps and requires an interior peak with absolute correlation ≥0.75 and ≥0.012 separation from any candidate at least 75 ms away. See `fit.json` for signed axis and offset, sensitivity range, fit window and input provenance. |
| D3-EVAL-CAPTURE-001 | About 23 s of acquisition plus verification. Follow the same terminal phases with a fresh independent motion take in the intended roll workload. | The same camera signature, a fresh bias check, the sealed fit associated with the orientation confirmation, the same frame checks, and ≥70% continuous coverage at the fitted offset. See the capture outputs and the fit manifest reference in `capture.json`. |
| D3-OFFLINE-001 | Offline render, strict frame-lineage checks and metric computation. | At least 75% common feature pairs, ≥0.08°/frame raw image-rotation RMS, ≥15% RMS rotation reduction and ≤5% invalid area in every frame. See `result/metrics.json`, `frames.csv`, `raw_same_crop.mp4`, `stabilized.mp4`, and `comparison.mp4` within `result/` and the analysis `provenance.json` in the run root. |

## Evidence and failure handling

The CLI returns PASS (0) for a completed software gate, FAIL (1) for rejected evidence or a failed run, and BLOCKED (2) for an unavailable prerequisite or missing operator confirmation. Review `outcome.json` and stderr. On cancellation or failure, stop the sequence and keep the partial CSV, video or encoder logs. Use Ctrl+C in the foreground terminal to cancel an active recording. Review any restart with the Technical Lead and give the new take a fresh path. An analysis that finishes rendering but fails a quality gate retains its comparison and reports the failed gates.

Each completed or rejected run with writable storage records `experiment.json`, `outcome.json` and `SHA256SUMS`. Verify a run from inside that directory with `sha256sum -c SHA256SUMS`. The manifest covers evidence files in the run, including encoder logs, and excludes itself. Analysis records reference the source manifests and Git revisions. Preserve originals and share reviewed numeric metadata separately from private video and snapshots. Keep consumer-generated files outside sealed run directories.

Original camera sensor times and host callback times are stored in integer nanoseconds on CLOCK_BOOTTIME. MPU6050 records keep raw register counts, host observed data-ready time and read-start/read-end times in the same host clock domain within each recording. Container presentation time is separate and CFR. The offset convention is `t_camera = t_imu + offset_ns`. The estimated offset is effective for this camera profile, mount and polling path. It can include exposure, transport and observation delay. Its near-peak range describes fit sensitivity. Intervals at or above 10 ms break IMU continuity. The evaluator reports the exact retained source range and excluded frame count.

Both sides use the same 1.15× center crop. The roll model approximates the optical center with the image center, uses 15-frame lookahead and 0.85 smoothing strength, and assumes square pixels and a mostly static scene with little translation. The current exercise leaves camera intrinsics, distortion, three-axis extrinsics and rolling-shutter calibration open. Results can support a provisional offline roll claim after physical review. Production calibrated live operation retains its separate measured-calibration requirements.
