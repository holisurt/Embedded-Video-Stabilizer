# Embedded Video Stabilizer

Project 16 for Embedded Multimedia Systems at Hanoi University of Science and Technology, semester 20261. Ha Trung Dung, Pham Huy Hoang and Ha Duyen Hung are building a handheld video stabilizer using timestamped gyroscope data.

The assignment handoff calls for a Raspberry Pi 4 or 5, camera, IMU, OpenGL ES warping, hardware H.264 encoding and camera–IMU timestamp synchronization. The team also needs a calibration tool, an evaluation report, UML and SystemC models, and a rigid camera–IMU rig. The original assignment PDF remains unverified.

The three-layer design acquires camera frames and gyro samples, aligns their timestamps and smooths the orientation trajectory, then warps frames and encodes the stabilized video. OpenCV is the offline reference. The Pi target uses EGL/OpenGL ES and a verified path from processed frames to the hardware encoder.

## Day 0 baseline

The host baseline includes a Python configuration loader, a measured-calibration input guard, a synthetic 1280×720 OpenCV warp test and a C++17 SystemC example. The camera–IMU pipeline remains planned. The 720p30 setting is a design target. Pi boot, power under load, camera modes, IMU, GPU and encoder still require device evidence.

The host checks reuse Python 3.14, NumPy, OpenCV, GCC/G++ and SystemC on Ubuntu. From the repository root:

```bash
./scripts/check_host.sh
./scripts/smoke_test_host.sh
```

The smoke test uses Python 3.11+ with NumPy and OpenCV already importable, and a C++17 compiler with a compatible SystemC pkg-config entry. It runs without Python package installation. See [development](docs/DEVELOPMENT.md) for optional environment setup.

For hardware bring-up, confirm the Pi OS image boots with suitable 5.1 V / 3 A power. Use a known Pi endpoint, keep power disconnected while installing the Camera Module 2 or GPIO wiring, and verify the pinout for the selected IMU breakout. Run `scripts/check_pi.sh` directly on the verified device for read-only inventory.

## Repository guide

| Path | Contents |
| --- | --- |
| [CONTEXT.md](CONTEXT.md), [ROADMAP.md](ROADMAP.md), [PROGRESS.md](PROGRESS.md) | Project baseline, milestones and current evidence |
| [docs/](docs/) | Requirements, architecture, hardware, testing and development |
| `src/`, `configs/`, `tests/` | Python package, profiles and reproducible host tests |
| `model/`, `benchmarks/` | Timing model, UML workspace and evaluation guidance |
| `scripts/`, `reports/` | Environment probes and academic handoffs |
| `data/`, `outputs/` | Local recordings and generated evidence, ignored by Git |
