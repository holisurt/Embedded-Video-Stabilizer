# D2-CLOSE-001 — Day 2 engineering handoff

**PRE-RIG INTEGRATION BOUNDARY REACHED**

**PASS for the headless Day 2 pre-rig scope.** Recommended profile is **1280×720 at 30 FPS** with the provisioned 4 Mbps setting. The complete synthetic replay and 720p live diagnostic passed 30-second acceptance, and the 720p diagnostic camera → V3D → hardware H.264 path passed 120 seconds with all 3600 camera frames decoded. HDMI and preview-enabled benchmarking were intentionally deferred by the operator.

| Milestone | Status | Evidence |
| --- | --- | --- |
| D2-ENV-001 | PASS | SSH host key, ARM64 board identity, Python 3.13.5, archive deployment and Pi native build. [Handoff](D2-ENV-001.md) |
| D2-ACQ-001 | PASS | Camera capture, actual size/format/stride, sequence and timing at all three profiles. [Handoff](D2-ACQ-001.md) |
| D2-ACQ-002 | PASS | 200 Hz diagnostics, raw register counts and bias guard, with independent retry after a rejected unstable window. [Handoff](D2-ACQ-002.md) |
| D2-SYNC-001 | PASS | Concurrent camera and IMU logs, clock semantics, queue bounds, timestamps and loss accounting. [Handoff](D2-SYNC-001.md) |
| D2-NATIVE-001 | PASS | C++17 CMake/CTest and V3D invocation through the strided C ABI. [Handoff](D2-NATIVE-001.md) |
| D2-GPU-001 | PASS | Actual V3D passes shader execution and inverse homographies at each size. [Graphics handoff](D2-GPU-002.md) |
| D2-GPU-002 | PASS | 24 CPU/GPU cases, exact identity, full mask agreement. [Graphics handoff](D2-GPU-002.md) |
| D2-ENC-001 | PASS | Verified `/dev/video11` and the transformed marker in strictly decoded H.264. [Handoff](D2-ENC-001.md) |
| D2-PIPE-001 | PASS | Four modes including calibrated mode guard, synthetic quality, live diagnostic, overload and SIGINT drain. [Handoff](D2-PIPE-001.md) |
| D2-PREVIEW-001 | SKIPPED | HDMI intentionally disconnected. Synthetic hardware-encoded MP4 is available for host playback. |
| D2-PERF-001 | PASS | Three 30-second profiles, 120-second 720p diagnostic, no throttle or unexplained frame loss. The matrix command's isolated IMU startup rejection passed targeted retest. [Handoff](D2-PERF-001.md) |
| D2-CLOSE-001 | PASS | Host and Pi verification, traceable output, practical demo commands and scoped pre-rig closure. |

## Reproduction and artifacts

```bash
./scripts/deploy_pi_day2.sh pi@raspberrypi.local --local-sdk
# In the deployment directory printed by the script:
./scripts/benchmark_pi_day2.sh demo 30
export PYTHONPATH="$PWD/src"
python3 -m embedded_video_stabilizer.hybrid --profile 720p run LIVE_DIAGNOSTIC_WARP outputs/demo-120s --seconds 120
```

Use fresh run IDs. Additional single-profile commands, explicit mode guards and preview steps are in [Day 2 runtime](../../docs/DAY2_RUNTIME.md). For laptop playback, `outputs/day2/pi-followup/optimized720-quick/stabilized.mp4` is a strictly decoded synthetic clip produced on the Pi.

| Evidence | Location |
| --- | --- |
| Pi 30-second matrix and 120-second raw reports, videos, CSV, logs | `~/project16-day2/run.F6YS3EhH/outputs/day2-long/` and `outputs/sustained-120/` in that deployment |
| Host copies of sanitized KPI and thermal/encoder logs | `outputs/day2/pi-long/`, `outputs/day2/pi-sustained/` |
| Synthetic 720p video, representative Pi CPU/GPU images and recovery results | `outputs/day2/pi-followup/` |
| Host regression, sanitizer and Day 1 reproduction evidence | `outputs/day2/host-prefetch.log`, `outputs/day2/build-san/`, `outputs/day2/day1-final.log` |

Host regression passed 28 unit and 4 integration tests plus the SystemC five-event simulation. The Day 1 reproduction passed all three scenario gates. On Pi 3.13.5, the optimized deployment exited 0 with 28 unit tests, all 4 integrations (including the V3D bridge) and native CTest. The host ASan/UBSan native test passed with leak detection disabled because the sandbox could not run LeakSanitizer. Git diff whitespace and scope reviews covered 47 UTF-8 source/documentation paths against the Day 1 baseline. The review found no credential signatures, generated media, large binaries or unrelated changes. The copied 720p synthetic H.264 decoded on the laptop at 150/150 frames, and representative CPU/GPU comparison images were inspected.

The runtime archive was `daa69496e054c581aed22fd91ad74b085866f02b`. The Day 2 work started from `76685e7efb26fc51feb73f0a5df3267b6a4751ea`. Local checkpoints preserve native implementation, pre-rig I/O and transport, the V3D exact-texel correction, encoder progress and bounded replay decoding. Use `git log 76685e7..HEAD --oneline` and `git status --short --branch` for the repository state and the closure checkpoint. Generated media, raw sensor data and device logs remain ignored.

## Next-session physical prerequisites

- A stationary, rigid common assembly with secure camera and IMU mounting, unchanged relative orientation and strain relief for ribbon and I2C leads. Disconnect power before wiring or mechanical changes.
- Record camera orientation, sensor mode and physical IMU axis labels after assembly. Prepare calibration imagery and an independent stationary bias observation.
- Measured per-mode intrinsics, camera–IMU extrinsics, and matched motion data for signed clock-offset fitting are required before enabling real gyro-driven stabilization. Real quality evaluation requires same-source footage recorded on the verified rig.

Physical extrinsics, motion-based temporal calibration and real stabilization quality are **BLOCKED** at the Day 2 stop boundary. The recorded pipeline performance is for synthetic or known diagnostic transformations.
