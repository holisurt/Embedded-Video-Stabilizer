# Verification plan

Use `PASS`, `FAIL`, `BLOCKED`, `SKIPPED`, `UNVERIFIED` and `PLANNED` as described in AGENTS.md. Record command, run time, relevant configuration, device and tool versions, exit code, observations and a local log reference for longer runs. A capability listing, synthetic result, or a compiler test can only pass its stated check.

| Test ID | Procedure and acceptance | Current evidence |
| --- | --- | --- |
| HOST-ENV | Run `scripts/check_host.sh`; required tools report versions and NumPy/OpenCV import. | PASS |
| HOST-CFG | Parse defaults and overlays, validate backend and queue constraints, and reject missing/unmeasured hardware calibration. | PASS |
| HOST-LAYOUT | Import each module in the src layout without device dependencies. | PASS |
| HOST-WARP | Verify on synthetic 1280×720 image that identity preserves pixels and known translation moves the marker exactly. | PASS |
| TOOL-SC | Build and link C++17 SystemC; observe five frames at 33.333 ms intervals ending at 166.665 ms simulation time. | PASS |
| PI-BOOT | Cold boot verified Raspberry Pi OS Lite 64-bit image and record model, OS, architecture and RAM. | PASS, operator-reported |
| PI-SSH | Connect to the operator-confirmed endpoint and known host key; verify board identity in the remote shell. | PASS, operator-reported |
| PI-PWR | Confirm suitable supply; record current and historical throttling at idle and under the agreed sustained workload. | PASS for operator-reported supply and camera workload |
| CAM-ID | Detect physically installed camera and record actual sensor and supported modes. | PASS, local capture log and operator report |
| CAM-META | Capture real frames at selected mode; record per-frame sensor timestamp, clock domain, exposure, host time and any gaps. Verify semantic reference against device documentation or device evidence. | UNVERIFIED absolute semantics. Relative PTS cadence PASS. |
| IMU-ID | Verify selected breakout, wiring, bus and device identity with the approved procedure. | PASS, local component logs |
| IMU-RATE | Record stationary and motion samples, measured rate, loss, FIFO behavior and acquisition vs. read timestamp quality. | PASS for component timing. UNVERIFIED loss/completeness and sensor acquisition timing. |
| CAL | Capture chessboard and stationary/motion measurements from a rigid rig, validate intrinsics/extrinsics and temporal fit, and report residuals. | BLOCKED |
| SYNCH | Recover injected positive and negative offsets within a fixture-specific tolerance. For real capture, use device clock evidence, timing quality and motion alignment residuals. | PASS synthetic. Real motion fit BLOCKED. |
| QUAT | Verify known angles and axes, noncommuting updates, normalization and sign continuity. | PASS |
| CPU-WARP | Verify project homography direction and crop on deterministic fixtures, including invalid regions. HOST-WARP checks the library only. | PASS |
| C03-CPU-XYZ | Validate noncommuting XYZ, individual axes and stationary motion on decoded synthetic video. Inject signed offsets, broken sample lineage and invalid timestamps. Verify measured calibration rejection. | SYNTHETIC PASS. Measured replay requires a validation artifact from an independent holdout. [Evidence](DAY3C_C03.md) |
| C04-CPU-GLES | Compare pre-encode CPU/GLES color, masks and landmarks on stationary, X, Y, Z and XYZ fixtures. Check signed direction, row order and half-pixel sampling. | HOST SYNTHETIC PARITY PASS on llvmpipe. Pi V3D parity and performance are unmeasured. [Evidence](../reports/handoff/D3C-C04.md) |
| GPU-WARP | Verify EGL/GLES backend/renderer and match CPU output within a documented workload tolerance. | UNVERIFIED homography. Context and shader readback PASS per operator. |
| ENC-HW | Prove hardware input from GPU-processed frames, identify node/driver, then decode H.264 and check the warped content and timestamps. | UNVERIFIED processed-frame input. Standalone encoder PASS. |
| PIPELINE | On the calibrated rig, record and replay synchronized metadata and produce decodable raw and stabilized outputs with accounted frame lineage. | BLOCKED |
| SUSTAIN | Run at the proposed target; record run duration, effective FPS, latency, drops, thermal flags, utilization and memory. Agree acceptance bounds before the run. | BLOCKED |
| EVAL | Analyze aligned raw, gyro, and feature baseline when available for the same source. Include reproducible motion, ITF and crop/distortion measures. | PASS synthetic. Real quality BLOCKED. |
| NET-AP | Read advertised host adapter capabilities. | PASS |
| NET-DEMO | Verify Pi association, address, SSH/demo path and local operation without Internet. Record Ethernet fallback result when available. | UNVERIFIED |

`scripts/check_pi.sh` was SKIPPED on the x86_64 laptop after the hardware guard. The Pi checks above require verified hardware. Scripts do not configure the Pi or network.

## Benchmark evidence

Use the workload and evidence plan in [benchmarks/README.md](../benchmarks/README.md). Record comparison settings in the evaluation report. A frozen scene, removal of intentional motion, or aggressive crops can inflate stability metrics.

## Day 1 fixture gates

The following gates are set before running the deterministic 720p30 workload. Use five seconds (150 frames) per scenario, 200 Hz synchronized synthetic gyro, 15 frames of lookahead, strength 0.5, zoom 1.15 and queue capacity 24. All generated clips must decode fully with matching dimensions/rate, exactly 150 frame IDs and zero losses. Evaluation uses the original timestamp rows and decodes to EOF.

| Gate | Threshold and rationale |
| --- | --- |
| Orientation | Maximum geodesic reconstruction error ≤0.03° for 2° sinusoidal roll at 5 Hz plus a linear roll in the deliberate-motion case. At 200 Hz, trapezoidal integration and interpolation contribute sub-hundredth-degree errors for this signal, with margin for frame timestamp rounding. |
| Stationary | Jitter ≤1e-6 °/s in both trajectories, zero invalid warp pixels and all marker frames tracked. This tolerance covers numerical roundoff. |
| Shake | ≥35% angular high-frequency reduction, measured by RMS successive differences of interval angular velocity. The broad symmetric window suppresses the 5 Hz component, and blending at strength 0.5 leaves approximately half the amplitude. |
| Deliberate motion | Interior slow roll slope error ≤5% relative to injected 3 °/s, and ≥35% high-frequency reduction. The linear trend is preserved by a symmetric averaging window away from boundaries. |
| Crop and image marker | Max invalid area ≤0.1% per rendered frame at zoom 1.15 on these scenes, with explicit per-frame masks summarized in CSV. Track the same magenta marker in all frames of both decoded clips. For moving scenarios, its RMS residual against the intended analytic projection must improve ≥25% with the same center zoom in the raw and stabilized coordinate systems. Margin allows for codec and edge-window effects. |

Throughput is elapsed wall time from loading replay inputs through closing the software writer and writing lineage. Fixture synthesis and evaluation are timed separately. These gates cover synthetic algorithm behavior only.

## Verified Day 1 evidence

| Command | Outcome |
| --- | --- |
| `./scripts/check_host.sh` | Exit 0, 13 probes on Python 3.14.4, NumPy 2.3.5 and OpenCV 4.10.0. |
| `./scripts/smoke_test_host.sh` | Exit 0, 24 unit and 3 integration tests, five SystemC events through 166.665 ms. |
| `./scripts/reproduce_day1.sh verified` | Exit 0, all three scenario gates PASS. 150 raw and 150 stabilized frames per scenario with zero missing or rejected IDs. |
| `ffmpeg -nostdin -v error -xerror -i <clip> -f null -` and `ffprobe -count_frames` | Exit 0 for six clips. Confirmed 150 frames each at 1280×720, 30 FPS, MPEG-4 Part 2. |
| Verify `frames.csv` against `orientations.csv` | Exact match of frame ID, camera sensor timestamp and CFR PTS for all 450 rows. |

The metrics, numerical tolerances, provenance and timing boundaries are recorded in [D1-CORE-003](../reports/handoff/D1-CORE-003.md). Pi component versus integrated evidence is in [hardware](HARDWARE.md).

## Day 2 graphics and transport gates

Define CPU/GPU tolerances before evaluation. On common valid pixels, maximum mean absolute channel error is 0.75 intensity units, P99 is 4 and maximum is 12. OpenCV quantizes interpolation weights and GPU texture units may round differently. Require exact identity pixels, ≥99.99% mask agreement, black GPU invalid pixels and ≤0.35 px marker disagreement. Integer translation also has an independent analytic marker target. For the H.264 processed marker test, require 30 decoded frames with ≤3 px centroid error for a (+36, +18) pixel shift. The larger tolerance accommodates 4:2:0 chroma subsampling and lossy compression.

All 360p30, 540p30 and 720p30 cases require the actual V3D renderer for Pi acceptance. Host testing can explicitly allow another EGL renderer and is reported separately. Evaluate normal paced runs at ≥29.7 FPS, with zero unexplained loss or unexpected overflow and no throttle flags during the accepted run. Report variants exceeding or missing the gate at their actual settings.

Day 2 Pi tests passed using Python 3.13.5 (28 unit and 4 integration tests after build) and native CTest. The host regression passed the same 32 Python tests with the EGL bridge enabled, plus SystemC and the three Day 1 fixture gates. Host sanitizer tests passed with ASan/UBSan and LeakSanitizer disabled because the sandbox rejected its ptrace-dependent operation.

On the Pi, 24 CPU/GPU cases passed with 100% mask agreement, exact identity and maximum analytically checked encoded-marker displacement error below 0.82 px across all validated profile dimensions. The 360p overload is a deliberate drop-accounting check. It produced 74 decoded frames from 150 capture IDs with 76 accounted drop-newest events at queue capacity 24. The HDMI physical test is SKIPPED by operator direction.

## Day 2+ regression and reliability

Run the commands in [Pre-rig experiments](../archive/pre-rig-performance/) with fresh output paths. Native Release CTest passed three checks on the host and Pi, including isolated shader and framebuffer initialization failure modes. The full host ASan, UBSan and LeakSanitizer run passed the same three checks outside the tracing sandbox. The three Day 1 replay acceptance gates and the host SystemC smoke also passed. The H.264 verification regression uses an independent seven-frame clip to exercise strict decode count, incorrect expected count and incorrect FPS.

The Pi short reliability suite passed ten controlled starts and stops across the three resolutions. Startup and active-run interrupts produced zero and 57 verified frames respectively. Eight normal runs decoded 60 frames each. The overload case accounted for 120 input frames as 63 decoded and 57 dropped at the intentional queue overflow. Encoder, IMU and storage fault tests run without disconnecting hardware or consuming the Pi's free space.

The accepted 900-second 720p30 run strictly decoded 27000 frames with watchdog exit 0, zero camera sequence gaps, no application frame drops and 56.0 °C peak with `0x0` flags. The IMU report exposes 11 polling gaps over 10 ms. The preceding attempts and their RSS and deadline failures remain recorded. The host and final Pi each passed 39 unit and 9 integration tests. The final three-resolution matrix passed all 36 commands. [Day 2+ results](../reports/handoff/D2X-CLOSE-001.md)

## Day 2++ IMU timing

The measured replay contract rejects injected intervals of 10, 20, 50, 100 and 440 ms even when metadata declares a permissive limit. The valid control uses the same measured-input contract. The IMU writer tests cover ordered final drain, injected disk error and a stalled writer with a deliberately small queue to verify explicit overflow and lack of writer backpressure on the capture call. The Pi experiment retains the original live modes and publishes separate video and IMU timing outcomes. See [timing hardening and evidence](../reports/handoff/D2XX-CLOSE-001.md).
