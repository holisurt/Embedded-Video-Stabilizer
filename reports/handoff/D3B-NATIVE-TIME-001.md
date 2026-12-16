# D3B-NATIVE-TIME-001 · Native IMU temporal qualification

## Stationary closeout

The operator ran both accepted checks on Pi 4 at `ee0c30ad86154e5de92a3c13aca8f05988728905`, with the native MPU6050 backend and the bounded GPU worker. The confirmation archive SHA-256 is `ec9091cc78219f6fcba9e10a5733003b32f39335b5a9d5e9bd02238ec5580269`. The host matched all 28 archived files byte-for-byte to the extracted copies and verified 26 payloads across two manifests. Source IDs, original sensor times, camera crop, GPU and IMU timing, fresh bias windows, FIFO state, temperature and flags reconcile with the sealed metrics. Screening references the formal stationary manifest. The earlier two-invalid-frame B04.2 at `7779c69` remains a historical FAIL.

| Stationary check | GPU completions | Steady GPU FPS | Active IMU Hz | Active/total IMU observations | Maximum active interval | Peak sampled temperature |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| B04.2 formal PASS | 240/240 | 29.98947 | 199.99731 | 1,594/2,207 | 6.609304 ms | 35.5 °C |
| 60-second screening PASS | 1,800/1,800 | 30.004864 | 200.002866 | 11,992/12,604 | 8.071298 ms | 36.5 °C |

Both runs had zero ≥10 ms intervals in the active window, the full CSV and the received pose stream. Both had zero invalid, dropped and bypassed frames, zero native IMU and GPU FIFO overflows, and throttling flags `0x0`. Screening median sensor-to-GPU-done latency was 555.056377 ms in the streaming phase. Synchronous warp-call median was 11.841335 ms across all frames and 11.842584 ms in the streaming phase. These are software timings. Stationary acceptance leaves moving-camera performance, optical timing transfer, and final production calibration open.

The host reverified the FIX matrix (211 archive members matched, 16 manifests, 195 entries), Phase 3A (15 manifests, 90 entries), B03 (3, 15), historical B04 (2, 20) and the earlier IMU matrix (8, 82). The Technical Lead's matrix analysis reported 78 Python ≥10 ms intervals over complete runs, 22 active, zero gaps for the six native arms, and all 12 invalid frames mapped to IMU gaps under the Phase 3A offset. The GPU worker eliminated the large synchronous recovery backlog in those trials.

Reproduce the stationary audit on the host using the transferred copies and a fresh output directory.

```bash
confirmed=/home/duyenhung/phase3b-b04-confirmed.na02nm
work=/home/duyenhung/phase3a-evidence.3DHRPk/day3-20261215T143854Z
PYTHONPATH=src python3 -m embedded_video_stabilizer.native_timing audit-b04 \
  --workset "$work" --confirmed "$confirmed" --archive "$confirmed/B04_CONFIRMED.tar.gz" \
  --suite "outputs/b04-closeout-$(date -u +%Y%m%dT%H%M%SZ)"
```

## Qualification and first operator experiment

| Item | Setting |
| --- | --- |
| Experiment | D3B-NATIVE-TIME-A, first of two independent estimates and one frozen-candidate holdout |
| Objective | Measure the effective signed timing offset of the native data-ready observations relative to camera SensorTimestamp in a raw H.264 workload |
| Prerequisites | Accepted Pi 4 native B04.2 and screen, rigid unchanged Prototype V1, fan off, original power and camera profile, static textured scene and steady lighting |
| Camera and gyro | 960×540 at 30 fps, rotation 0°, 1920×1080 10-bit sensor, crop (688, 700, 1920, 1080), MPU6050 at 200 Hz, same native shared library as the accepted stationary runs |
| Acquisition | About 2 seconds for a fresh stationary bias, approximately 20 seconds of camera capture, and a short IMU tail. Strict encoding verification runs after acquisition. |
| Output | `$suite/estimate-a/`, a new sealed directory |

The operator runs the deploy script from the host checkout. It transfers the committed source to a new deployment directory using the existing trusted Pi host entry.

```bash
cd '/home/duyenhung/Desktop/Embedding System/TermProject'
revision=$(git log -1 --format=%H -- src/embedded_video_stabilizer/native_timing.py)
./scripts/deploy_pi_day3.sh pi@raspberrypi.local "$revision" --native
```

In the foreground Pi terminal, enter the **new** directory printed by deployment. The build recipe below reproduces the native components using the existing Pi-local SDK, when a build is needed for review or later work. The qualification uses the accepted library in the old deployment, so a new build is optional for this recording. Use the first build command when the Pi already has the EGL and GLES development files, or the second when using the local SDK. The build helper runs native CTests. No packages or operating system changes are needed.

```bash
./scripts/build_pi_day3b.sh
# SDK alternative for the same build
./scripts/build_pi_day3b.sh --sdk-root "$HOME/project16-day2/run.Ymf5Hb2z/outputs/sdk-download/root"
```

Run the following setup from the new deployment. The confirmation input is the directory that contains the existing `stationary-confirmation/` and `screening/` runs. The manifest checks below select the exact pair copied into the operator's archive. If the runs were archived outside the old deployment, set `confirmed` to their parent and verify both hashes before continuing.

```bash
export PYTHONPATH=src EVS_I420_BACKEND=libyuv
base=/home/pi/project16-day3/run.rT2PFvhW
work=/home/pi/project16-day3/run.fPaAxe3G/outputs/day3-20261215T143854Z
imu_lib="$base/build/day3b/libevs_imu.so"
find "$base/outputs" -type f -path '*/stationary-confirmation/SHA256SUMS' -exec sha256sum {} +
confirmed=$(find "$base/outputs" -type f -path '*/stationary-confirmation/SHA256SUMS' -exec sha256sum {} + |
  sed -n 's|^81fc4896407b0f908ddc3e3775e1f985f3e070320676e22e04b032204d96358f  \(.*\)/stationary-confirmation/SHA256SUMS$|\1|p')
test -d "$confirmed" &&
  printf '%s  %s\n' \
    '22e2da905fd783e2a1e8bef3f2dcd54a5389617efde6d5c7ae501c0e89f1aa85' "$confirmed/screening/SHA256SUMS" \
    '8e0e7e33dc22b1d49d6a547ce1fdf3a7de2ca971c93e86a2b0b1a25c8d459c8c' "$imu_lib" |
  sha256sum -c -
```

Review both `OK` lines before proceeding. Record the concrete `suite` path in the operator log for the whole sequence. Execute the following first recording after Technical Lead review.

```bash
suite="outputs/native-timing-$(date -u +%Y%m%dT%H%M%SZ)"
common=(--workset "$work" --confirmed "$confirmed" --suite "$suite")
python3 -u -m embedded_video_stabilizer.native_timing record "${common[@]}" --role estimate-a --imu-library "$imu_lib"
```

Type `READY` at the local prompt. Stay still at `BIAS_STATIONARY` and `START_STATIONARY`. At `BEGIN_GENTLE_ROLL` near second 4, vary cadence and direction around the lens axis without substantial pan, tilt or translation. Use several nonperiodic changes rather than repeating a fixed rhythm. At `STOP_MOTION` near second 16, hold still until `CAPTURE_FINISHED`. Keep the same power, mount, framing and camera profile over all three recordings. The fit uses camera frame IDs 120 through 480 to bracket the nominal motion phase.

On `FAIL`, `BLOCKED`, uncertain framing/motion, mount change, unexpected loss indicators or operator interruption, stop the sequence and preserve the directory. Use Ctrl+C to interrupt. A prior-directory conflict stops before acquisition. The 70 °C limit, current throttle/undervoltage and newly latched flags trigger the existing health stop. Other stop causes include missing telemetry, camera mismatch, acquisition/writer error, FIFO or camera losses, incomplete strict decode, rejected stationary bias and insufficient continuous coverage. A repeat requires an explicit Technical Lead decision and a fresh suite. Do not replace a take after viewing its correlation result.

## Fixed sequence and predeclared gates

Run one command at a time and wait for review of each result before triggering the next physical recording. Offline actions can run on the trusted host with intact copies of all sealed data, the corresponding `common` paths, and this source revision. Bring intact prerequisite analysis directories back to the Pi if fitting on the host. Seal verification needs the original local media.

```bash
python3 -m embedded_video_stabilizer.native_timing estimate "${common[@]}" --role estimate-a

# After review of A, a new motion sequence under the same acquisition workload
python3 -u -m embedded_video_stabilizer.native_timing record "${common[@]}" --role estimate-b --imu-library "$imu_lib"
python3 -m embedded_video_stabilizer.native_timing estimate "${common[@]}" --role estimate-b
python3 -m embedded_video_stabilizer.native_timing freeze "${common[@]}"

# After review of both fits and the frozen candidate
python3 -u -m embedded_video_stabilizer.native_timing record "${common[@]}" --role holdout --imu-library "$imu_lib"
python3 -m embedded_video_stabilizer.native_timing qualify "${common[@]}"
```

| Gate | Threshold and rationale |
| --- | --- |
| Raw data and support | 600 strict-decoded frames; consecutive camera and IMU IDs, finite values, unchanged camera signature, no clipped gyro counts or acquisition drops. Use one continuous IMU section for all 401 offsets. Require ≥90% of camera frames and the entire nominal roll phase with both bounding frames. This tightens the Phase 3A 70% minimum while retaining up to 60 stationary margin frames. Intervals ≥10 ms break support. |
| Excitation and tracking | Phase 3A thresholds of ≥80% dominant-axis energy, ≥4°/s absolute peak of the bias-corrected fixed-axis projection, ≥75% finite visual pairs and ≥2°/s visual-rate standard deviation. |
| Axis | Keep the Phase 3A signed unit axis fixed. The dominant SVD vector must be within 10° modulo sign. At 10° the projected component of a pure rotation retains approximately 98.5% of its magnitude. SVD sign is arbitrary. The sign of optical correlation checks the fixed axis. |
| Correlation | Find the strongest absolute match in [−200,+200] ms at 1 ms spacing. It must be interior with signed correlation ≥+0.75. Its absolute correlation must exceed every peak at least 75 ms away by ≥0.012. Report the signed score at the historical −1 ms offset. |
| Sensitivity | Retain every grid score. Report the range spanning offsets within 0.005 signed correlation of the peak and require its full width ≤30 ms. The Phase 3A observed range is 28 ms across, so this allows two grid steps beyond that width. The range measures sensitivity of this fit to its offset and stimulus. It has no statistical confidence level. |
| Freeze | A and B peaks must agree within 5 ms, one nominal IMU period. Freeze their rounded midpoint on the grid, breaking exact ties downward. Its signed score in each original take must be ≥0.75 and at most 0.005 below that take's peak. |
| Independent check | The held-out take must pass the fit gates, have a diagnostic peak within 5 ms of the frozen candidate, and yield a signed score ≥0.75 and no more than 0.005 below its peak at the candidate. Keep the frozen value even when the held-out peak differs. |

The offset convention is `t_camera = t_imu + offset_ns`. Positive moves IMU observations later on the camera time axis. Native `ready_ns` is sampled on CLOCK_BOOTTIME immediately after reading a set data-ready status bit at register 0x3A. Separate timestamps bracket the 14-byte data burst. No time is inferred from periodic sample IDs or video PTS. A later native observation of the same motion shifts the fitted effective offset in the negative direction. Projection subtracts the fresh stationary bias and uses the accepted Phase 3A axis. The analyzer trapezoid-integrates the projection on the supported native grid, samples accumulated angular change at camera-frame endpoints after applying the offset, divides by the camera interval, and compares those averages to the negative tracked image rotation divided by the same camera intervals. Centered Pearson correlation uses the same finite visual pairs for every offset.

## Evidence to review

- Each capture has `experiment.json`, `outcome.json`, `capture.json`, `frames.csv`, `imu.csv`, `cues.csv`, `thermal.csv`, `raw.mp4`, H.264 logs, encoder progress and `SHA256SUMS`. These identify the source revision, native and screening GPU library hashes, FFmpeg hash, encoder profile, operator READY, camera signature and exposure, original camera sensor and callback times, IMU ready/read times and register counts, full startup/active/tail IMU observations, per-take bias IDs and source seals. Keep private footage local or transfer it only through a copy explicitly authorized for review.
- The two fit directories and qualification contain `timing-fit.json` and `offset-curve.csv`. Review the retained frame range, active intervals ≥10 ms, tracked-pair fraction, axis dot and angle, projected rate peak/RMS, signed score, separation, sensitivity and historical-offset comparison. Preserve `frozen/candidate.json` and `qualification/qualification.json` with their manifests and stage links. The qualification records the two estimates, selected offset, capture identities, held-out result and source manifest digests.
- Check manifests in each sealed directory using `sha256sum --strict -c SHA256SUMS`. Preserve failure seals and keep any packaging outside evidence directories.

## Transfer to the eventual live workload

Raw H.264 qualification replaces GPU warp/dispatch with conversion and encoding. Different CPU load, video transport and sensor scheduling can change observed timing. Exposure and scene texture contribute to optical estimation sensitivity. The signed result is an effective offset for the captured workload and camera profile.

After all three raw-capture reviews and explicit Technical Lead approval, prepare a separate held-out timing run with the selected native binary, GPU worker and accepted 540p profile. Keep lookahead 15, strength 0.85, zoom 1.15 and the 10 ms support rule. Capture a bounded, synchronized raw optical reference with identical source IDs while V3D processes those frames. Use the frozen offset only, apply the same independent tracking and timing gates, and compare acquisition intervals, temperature/flags, camera and GPU queues, and frame accounting to the accepted stationary controls. Instrument added raw-reference load with a matched stationary control before the held-out motion step. Keep the enriched workload distinct if the optical reference changes timing or processing cadence. Separately evaluate actual stabilized output on the held-out sequence before claiming moving-camera quality.

A later live-roll validator should require the sealed raw qualification and matched GPU holdout, validated stage links and PASS states, unchanged fit and stationary manifests, exact acquisition/source/library and camera signature matches, and explicit Technical Lead authorization for that artifact digest and workload. Validate all compatibility fields before enabling native motion. Block absent or incompatible qualification. Only a future reviewed change may connect this validator to B04.3. The current native motion and production full-calibration guards still apply.

## Host verification

- Four native CTests passed, including observed MPU6050 gaps, overflow, injected I²C burst errors, incorrect identity and cancellation. Host smoke passed 67 Python unit tests, 30 integration tests and the five-frame SystemC simulation.
- Host refit of the original Phase 3A calibration independently reproduced −1 ms and the [−15,+13] ms sensitivity range, with maximum axis-component difference below 1e−15. Absolute correlation was 0.997470 on the host and 0.997448 on the original Pi run. The qualification uses the sealed original fit.
- Regenerated Phase 3A offline and streamed the same sealed 600-frame evaluation with exact camera IDs and timestamps and zero measured/smoothed pose and warp coefficient deltas against the offline reference. Host visual reduction was 43.278712% (0.437028 to 0.247888°/frame, 599 common pairs, zero invalid area), within the established cross-host limits for the accepted Pi 43.304742%. The CPU replay stabilized MP4 matched the previous host regression byte-for-byte.
- EGL llvmpipe replay passed 600/600 frames, 100% mask agreement, worst-frame MAE 0.180431, P99 1, max channel error 4 and the eight synthetic geometry checks. The original B03 Pi V3D replay evidence remains separately accepted.
- Review the CLI and audit in [native_timing.py](../../src/embedded_video_stabilizer/native_timing.py) and [native_screening.py](../../src/embedded_video_stabilizer/native_screening.py), shared capture/fitting in [temporary_rig.py](../../src/embedded_video_stabilizer/temporary_rig.py), the unchanged [live guard](../../src/embedded_video_stabilizer/live_roll.py) and [fault tests](../../tests/unit/test_native_timing.py).

SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED
