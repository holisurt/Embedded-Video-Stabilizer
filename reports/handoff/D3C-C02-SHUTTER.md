# D3C-C02 camera shutter comparison

**SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED.** The preceding offline replay found visible directional smearing before continuity failures in PITCH and YAW, with exposure around 20.5–25 ms. The operator reported verifying the C01 and C02 capture manifests again after reboot. This camera-only experiment compares the existing automatic exposure against a 9000 µs shutter request with automatic analogue gain. It uses the accepted C01 checkerboard geometry and the same 960×540/30 FPS CameraSource, hardware H.264 and 54-corner detector as C02. All C02 calibration thresholds remain unchanged. Pi exposure and detection outcomes are UNVERIFIED. [C02 protocol](../../docs/DAY3C_C02.md#camera-shutter-comparison) · [libcamera exposure and gain controls](https://docs.libcamera.org/v0.8.0/public-api/namespacelibcamera_1_1controls.html)

## Deploy from the laptop

From the repository root, package the current C02 scripts in a temporary deployment commit. This includes the existing continuity diagnostic changes and keeps the working branch intact. The development base is `c2b8d2a926aaaa60d3b2e1dd58529a7d89b6670c`.

```bash
(
  set -eu
  deploy_checkout=$(mktemp -d /tmp/c02-shutter-deploy.XXXXXX)
  git clone --quiet --no-hardlinks . "$deploy_checkout"
  cp --parents scripts/{c02_shutter,c02_rotation,day3c_extrinsics}.py scripts/deploy_pi_day3.sh \
    src/embedded_video_stabilizer/capture/__init__.py "$deploy_checkout/"
  git -C "$deploy_checkout" add -- scripts src/embedded_video_stabilizer/capture/__init__.py
  if ! git -C "$deploy_checkout" diff --cached --quiet; then
    git -C "$deploy_checkout" -c user.name='Project 16 deploy' -c user.email='deploy@localhost' \
      commit -qm 'Prepare C02 shutter comparison'
  fi
  "$deploy_checkout/scripts/deploy_pi_day3.sh" pi@10.42.0.2 HEAD --c02
)
ssh -F /dev/null -t -o StrictHostKeyChecking=yes pi@10.42.0.2
```

## Run on the Pi

From the new deployment directory, keep the same C01 checkerboard, tablet brightness and scale, lighting, camera distance and neutral framing for both recordings. Keep the tablet stationary. Repeat the same rig motion amplitude, direction and cadence across the two recordings.

```bash
export PYTHONPATH=src
c01=/home/pi/project16-day3/run.T2f98nO7/outputs/c01-holdout-corners-20261217T145927Z/validation
run="outputs/c02-shutter-$(date -u +%Y%m%dT%H%M%SZ)"
python3 -m scripts.day3c_extrinsics shutter-test --c01 "$c01" --output "$run"
(cd "$run" && sha256sum --strict -c SHA256SUMS)
cat "$run/outcome.json" "$run/comparison.json"
```

Enter READY before each recording. The program records auto exposure first, followed by fixed 9 ms. The preview and IMU are idle during this experiment.

| Cue | Time from the first frame | Operator action |
| --- | --- | --- |
| SETTLE_STILL | 0–2 s | Hold the centered rig still for camera settling. |
| PITCH | 2–6 s | Tilt the whole rig up and down over the same range and cadence in both recordings. |
| YAW | 6–10 s | Sweep the whole rig left and right over the same range and cadence in both recordings. |
| STOP_MOTION | 10–11 s | Stop and hold still through CAPTURE_FINISHED. |

`comparison.json` lists exposure and gain distributions, detected/total frames and longest complete-detection miss for the combined PITCH/YAW motion and for each cue. Each arm retains the video, `frames.csv` with actual hardware metadata, and `detections.csv` with full-grid detection results for all 330 frames. If any motion frame in the fixed arm falls outside 8–10 ms, the trial reports FAIL and retains the measurements. A trial PASS establishes acquisition at the requested shutter range. Compare the detection metrics before drawing a conclusion about improvement, especially if the auto exposure already falls in the trial range or the motions differed. The experiment produces no new estimate A/B or holdout.

## Host verification

- Mocked Picamera2 checked that the auto recording requests the existing controls and the fixed arm requests manual exposure and automatic analogue gain. The callback retains actual exposure and both gain fields.
- A synthetic CLI integration run checked all 660 frame records, sealed the two arms and reproduced expected ratios and gap lengths, including a miss run crossing the PITCH/YAW boundary. An out-of-range fixed exposure returned FAIL and preserved evidence. An output inside a sealed trial was rejected. The six targeted C02 tests passed, exit 0.
- The commit-based deploy script was exercised through a local transport stub. The resulting archive imported the new shutter command with all runtime dependencies.
- Full host smoke passed, exit 0, with 95 unit tests, 38 passing integration tests, two opt-in skips and five SystemC events. Command was `EVS_NATIVE_LIBRARY="$PWD/build/b04-fix-host/libevs_gpu.so" EGL_PLATFORM=surfaceless ./scripts/smoke_test_host.sh`.
