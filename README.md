# Embedded Video Stabilizer

Project 16 for Embedded Multimedia Systems at Hanoi University of Science and Technology, semester 20261. Ha Trung Dung, Pham Huy Hoang and Ha Duyen Hung are building a handheld video stabilizer using timestamped gyroscope data.

The assignment handoff calls for a Raspberry Pi 4 or 5, camera, IMU, OpenGL ES warping, hardware H.264 encoding and camera–IMU timestamp synchronization. The team also needs a calibration tool, an evaluation report, UML and SystemC models, and a rigid camera–IMU rig. The original assignment PDF remains unverified.

The three-layer design acquires camera frames and gyro samples, aligns their timestamps and smooths the orientation trajectory, then warps frames and encodes the stabilized video. OpenCV is the offline reference. The Pi target uses EGL/OpenGL ES and a verified path from processed frames to the hardware encoder.

## Project 16 final demo

The experimental live XYZ demo runs on a Pi 4 with real camera and IMU input, V3D warping and hardware H.264 over Ethernet. The primary live layout is STABILIZED. The recorded final motion trial delivered all 416 sent frames from a 420-frame camera acquisition. The earlier cadence trial delivered 420/420 at 30.11 fps at the laptop. C02 remains FAIL.

[Download the course ZIP and Pi source archive](https://github.com/holisurt/Embedded-Video-Stabilizer/releases/tag/project16-demo-20261218) · [Three-terminal runbook](docs/EXPERIMENTAL_XYZ.md) · [Vietnamese results](reports/PROJECT16_RESULTS.vi.md) · [Evidence and checksums](reports/evidence/project16-demo/README.md)

## Day 1 offline reference

The host reference loads synchronized gyro and frame metadata, integrates native-rate orientation, smooths it with bounded lookahead and warps the decoded frames with OpenCV. The deterministic demo verifies stationary, shake and deliberate-motion scenarios. It uses software MPEG-4 Part 2 in MP4 containers. [Day 1 evidence](reports/handoff/D1-CORE-003.md)

Run from the repository root with Python 3.11+ and installed NumPy/OpenCV (FFmpeg backend). The host smoke checks also use a C++17 compiler and SystemC through pkg-config.

```bash
./scripts/check_host.sh
./scripts/smoke_test_host.sh
./scripts/reproduce_day1.sh run-01
```

Choose a fresh run ID for each full demo. Raw clips and timing, gyro, calibration and truth data go to `data/day1-run-01/{stationary,shake,deliberate}/`. Stabilized clips, pose and mask summaries, comparison images and metrics go to `outputs/day1-run-01/{stationary,shake,deliberate}/`. Both trees are ignored by Git. Comparison images place the crop-matched raw frame on the left and its stabilized counterpart on the right. Valid-mask images use white for sampled source coverage and black for invalid regions.

Individual steps use the same default 720p30 profile:

```bash
export PYTHONPATH="$PWD/src"
python3 -m embedded_video_stabilizer.offline generate data/example-shake --scenario shake --seed 16 --seconds 5
python3 -m embedded_video_stabilizer.offline --overlay configs/offline.toml stabilize data/example-shake outputs/example-shake
python3 -m embedded_video_stabilizer.offline evaluate data/example-shake outputs/example-shake --check
```

The default offline profile can replay measured data when the dataset declares synchronized same-motion capture and provides matching measured calibration and rectified frames. The `offline.toml` overlay requires synthetic data. The evaluation command uses the synthetic ground truth. Use `--check` for the documented 150-frame workload and omit it to inspect custom clips. [Data contracts](docs/ARCHITECTURE.md) · [Acceptance gates](docs/TESTING.md)

The Pi, camera, selected MPU6050, EGL/GLES context and standalone H.264 encoder have component evidence. The ordered bracket is pending. Day 2 hardware component integration can start while real calibration and real-quality evaluation wait for the rig. [Hardware evidence](docs/HARDWARE.md)

## Day 2 pre-rig integration

The hybrid implementation retains Python for timing, orientation and orchestration, and uses a C++17 EGL/GLES shared library with a GLSL homography shader. Hardware modes use diagnostic warps or bypass. Resolution profiles are 360p30, 540p30 and 720p30.

The Pi passed the three 30-second headless profiles and a 120-second 720p30 diagnostic with all 3600 frames decoded. Use 720p30 for the validated headless demo. [Day 2 runtime](docs/DAY2_RUNTIME.md) · [Pre-rig handoff](reports/handoff/D2-CLOSE-001.md)

## Day 2+ reliability

[Day 2+ commands](docs/DAY2X.md) reproduce the source audit, analytic replay suite, optional libyuv conversion and supervised Pi tests. The Balanced motion settings and the pre-rig calibration guard are preserved.

## Phase 3B live roll and HDMI · PASS

The project owner accepted the Raspberry Pi 4 Experimental Live Roll demo at 540p30. The final HDMI workload ran at 30.0127 FPS, wrote all 600 preview frames to the FFplay pipe with zero drops, and reduced roll RMS by 65.0007%. The native IMU offset was −3 ms and the maximum IMU interval was 9.320 ms. Mean sensor-to-pipe latency was 579.36 ms. [Final handoff](reports/handoff/D3B-CLOSE-001.md) · [Compact evidence](reports/evidence/phase3b/)

Phase 3B covers roll only. Feature displacement RMS increased by 24.94%, the final stationary phase was imperfect, and physical display latency was unmeasured. The final demo figures are owner-reported. The compact evidence preserves the manifest references for the verified headless runs and original failed HDMI preview.

## Repository guide

| Path | Contents |
| --- | --- |
| [CONTEXT.md](CONTEXT.md), [ROADMAP.md](ROADMAP.md), [PROGRESS.md](PROGRESS.md) | Project baseline, milestones and current evidence |
| [docs/](docs/) | Requirements, architecture, hardware, testing and development |
| `src/`, `configs/`, `tests/` | Python package, profiles and reproducible host tests |
| `model/`, `benchmarks/` | Timing model, UML workspace and evaluation guidance |
| `scripts/`, `reports/` | Environment probes and academic handoffs |
| `data/`, `outputs/` | Local recordings and generated evidence, ignored by Git |
