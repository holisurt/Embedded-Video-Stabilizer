# Verification plan

Use `PASS`, `FAIL`, `BLOCKED`, `SKIPPED`, `UNVERIFIED` and `PLANNED` as described in AGENTS.md. Record command, run time, relevant configuration, device and tool versions, exit code, observations and a local log reference for longer runs. A capability listing, synthetic result, or a compiler test can only pass its stated check.

| Test ID | Procedure and acceptance | Day 0 |
| --- | --- | --- |
| HOST-ENV | Run `scripts/check_host.sh`; required tools report versions and NumPy/OpenCV import. | PASS |
| HOST-CFG | Parse defaults and overlays, validate backend and queue constraints, and reject missing/unmeasured hardware calibration. | PASS |
| HOST-LAYOUT | Import each module in the src layout without device dependencies. | PASS |
| HOST-WARP | Verify on synthetic 1280×720 image that identity preserves pixels and known translation moves the marker exactly. | PASS |
| TOOL-SC | Build and link C++17 SystemC; observe five frames at 33.333 ms intervals ending at 166.665 ms simulation time. | PASS |
| PI-BOOT | Cold boot verified Raspberry Pi OS Lite 64-bit image and record model, OS, architecture and RAM. | BLOCKED |
| PI-SSH | Connect to the operator-confirmed endpoint and known host key; verify board identity in the remote shell. | BLOCKED |
| PI-PWR | Confirm suitable supply; record current and historical throttling at idle and under the agreed sustained workload. | BLOCKED |
| CAM-ID | Detect physically installed camera and record actual sensor and supported modes. | BLOCKED |
| CAM-META | Capture real frames at selected mode; record per-frame sensor timestamp, clock domain, exposure, host time and any gaps. Verify semantic reference against device documentation or device evidence. | BLOCKED |
| IMU-ID | Verify selected breakout, wiring, bus and device identity with the approved procedure. | BLOCKED |
| IMU-RATE | Record stationary and motion samples, measured rate, loss, FIFO behavior and acquisition vs. read timestamp quality. | BLOCKED |
| CAL | Capture chessboard and stationary/motion measurements from a rigid rig, validate intrinsics/extrinsics and temporal fit, and report residuals. | BLOCKED |
| SYNCH | Recover injected positive and negative offsets within a fixture-specific tolerance. For real capture, use device clock evidence, timing quality and motion alignment residuals. | PLANNED |
| QUAT | Verify known angles and axes, noncommuting updates, normalization and sign continuity. | PLANNED |
| CPU-WARP | Verify project homography direction and crop on deterministic fixtures, including invalid regions. HOST-WARP checks the library only. | PLANNED |
| GPU-WARP | Verify EGL/GLES backend/renderer and match CPU output within a documented workload tolerance. | BLOCKED |
| ENC-HW | Prove hardware input from GPU-processed frames, identify node/driver, then decode H.264 and check the warped content and timestamps. | BLOCKED |
| PIPELINE | On the calibrated rig, record and replay synchronized metadata and produce decodable raw and stabilized outputs with accounted frame lineage. | BLOCKED |
| SUSTAIN | Run at the proposed target; record run duration, effective FPS, latency, drops, thermal flags, utilization and memory. Agree acceptance bounds before the run. | BLOCKED |
| EVAL | Analyze aligned raw, gyro, and feature baseline when available for the same source. Include reproducible motion, ITF and crop/distortion measures. | PLANNED |
| NET-AP | Read advertised host adapter capabilities. | PASS |
| NET-DEMO | Verify Pi association, address, SSH/demo path and local operation without Internet. Record Ethernet fallback result when available. | UNVERIFIED |

`scripts/check_pi.sh` was SKIPPED on the x86_64 laptop after the hardware guard. The Pi checks above require verified hardware. Scripts do not configure the Pi or network.

## Benchmark evidence

Use the workload and evidence plan in [benchmarks/README.md](../benchmarks/README.md). Record comparison settings in the evaluation report. A frozen scene, removal of intentional motion, or aggressive crops can inflate stability metrics.
