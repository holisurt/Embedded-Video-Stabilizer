# D3-ROLL-001 — Prototype V1 roll toolkit and first operator handoff

Status: **SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED**. Physical preflight, stationary bias, final image orientation, provisional roll fit and independent real-motion improvement are UNVERIFIED on Prototype V1. The prior temporary-rig evidence remains in [TEMP-RIG-001](TEMP-RIG-001.md).

## First operator experiment — D3-PREFLIGHT-001

**Objective.** Establish that the selected Prototype V1 and current Pi deployment can support a new roll session. This step records a 15-frame camera metadata probe and checks the MPU6050 and H.264 encoder inventory.

**Required hardware state.** Use the confirmed Raspberry Pi 4 Model B on Raspberry Pi OS ARM64 with the established 5.1 V/3 A supply. The Camera Module 2 and MPU6050 on I2C-1 at address 0x68 must be connected and secure in the selected cardboard Prototype V1. Keep the fan off and leave the rig stationary. HDMI is optional. The camera image rotation is still UNVERIFIED.

**Exact deployment command on the host.** Run from the repository root on branch `development/day3-prototype-v1`. The supplied revision expression resolves the commit that introduced the Day 3 deployment script. Use the existing trusted host key for the confirmed endpoint.

```bash
./scripts/deploy_pi_day3.sh pi@raspberrypi.local "$(git log -1 --format=%H -- scripts/deploy_pi_day3.sh)"
```

**Exact command on Pi.** In the Pi foreground terminal, set the working directory to the printed `Deployment directory` (the fresh `~/project16-day3/run.XXXXXXXX` directory). Then run the following.

```bash
export PYTHONPATH=src EVS_I420_BACKEND=libyuv
work="outputs/day3-$(date -u +%Y%m%dT%H%M%SZ)"
python3 -u -m embedded_video_stabilizer.day3 preflight "$work/preflight"
```

**Expected duration and cues.** About 1–5 seconds after readiness, depending on tool and camera startup. Verify the required hardware state and enter `READY` at the prompt. Keep the rig still from `CUE START_STATIONARY` through `CUE CAPTURE_FINISHED`. There is no motion phase. The final line beginning with PASS, FAIL or BLOCKED identifies the experiment and output directory, followed by the structured summary.

**Acceptance and outputs.** The check requires ARM64 Pi 4, accessible `/dev/i2c-1` and `/dev/video11`, FFmpeg/FFprobe, the `h264_v4l2m2m` encoder entry, ≥256 MiB available storage, WHO_AM_I `0x68` and exactly 15 consecutive 960×540 observations with positive exposure, stable crop, no dropped frames and sensor intervals ≤50 ms. Review `$work/preflight/{outcome.json,preflight.json,frames.csv,experiment.json,SHA256SUMS}` and `throttling.txt` if present. Encoder inventory and the unrecorded camera rotation remain pending their own checks. The deployment writes `outputs/source-revision.txt`.

**Failure handling.** Stop after this step and send the status and reviewed metadata to the Technical Lead. For FAIL or BLOCKED, retain any files and the terminal error. Review dependencies, device permissions or hardware state before attempting a fresh path. Use Ctrl+C to abort if the setup is disturbed. Await review before proceeding to stationary bias, orientation or roll capture. The [remaining command and evidence reference](../../docs/DAY3_ROLL.md) specifies the downstream gates.

**Source and revision.** The deployed immutable revision is printed by the deployment script and recorded in the source-revision file and each run's `experiment.json`. The source checkpoint derives from `933383b`, with `main` preserved at `e50846b`. Key files are [day3.py](../../src/embedded_video_stabilizer/day3.py), [temporary_rig.py](../../src/embedded_video_stabilizer/temporary_rig.py), [live_capture.py](../../src/embedded_video_stabilizer/imu/live_capture.py) and [deploy_pi_day3.sh](../../scripts/deploy_pi_day3.sh).

## Host regression evidence

| Command | Result |
| --- | --- |
| `./scripts/check_host.sh` | PASS, exit 0. Python 3.14.4, NumPy 2.3.5, OpenCV 4.10.0 and SystemC 3.0.2 observed. |
| `cmake -S native -B build/day3-host -DCMAKE_BUILD_TYPE=Release -DEVS_TEST_SHADER_FAILURE=ON` and `cmake --build build/day3-host -j2` | PASS, exit 0. |
| `EGL_PLATFORM=surfaceless ctest --test-dir build/day3-host --output-on-failure` | PASS, exit 0. Three host native contract tests, including shader and framebuffer failure cases. |
| `EGL_PLATFORM=surfaceless EVS_NATIVE_LIBRARY=build/day3-host/libevs_gpu.so ./scripts/smoke_test_host.sh` | PASS, exit 0. 43 unit tests, 17 integration tests and five SystemC events ending at 166.665 ms. Includes the native EGL bridge. |
| `bash -n scripts/deploy_pi_day3.sh` and `git diff --check` | PASS, exit 0. The Pi deployment and experiments remain UNVERIFIED on the physical device. |

The synthetic tests cover signed +37 ms and −43 ms offset inputs, optical-axis orientation, the 10 ms continuity boundary, camera sequence rejection, startup bias rejection, operator readiness, sealed input verification, no overwrite, independent take and fit association, and unchanged raw video hashes after comparison. The synthetic comparison asserts greater than 35% rotation RMS reduction and exact matched output count. These figures are fixture assertions. The real-device gates and quality measurements require operator evidence. The calibrated live guard and historical Day 2++ results remain in force.
