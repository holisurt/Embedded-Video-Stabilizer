# Requirements and traceability

Source **A** is the assignment as transcribed in the project handoff, pending independent PDF verification. Source **P** is the project scope or engineering guidance in the handoff. Numerical profile values are proposed unless separately measured or approved.

| ID | Requirement | Source | Scope | Verification | Status |
| --- | --- | --- | --- | --- | --- |
| REQ-01 | Pi 4 or 5, camera, IMU and rigid handheld mount | A | MVP | PI-BOOT, CAM-ID, IMU-ID and rig inspection | BLOCKED |
| REQ-02 | WP1 camera and gyro timestamp alignment, retaining raw data | A/P | MVP | CAM-META, IMU-RATE, SYNCH with synthetic and real tests | BLOCKED on device for real evidence |
| REQ-03 | Camera intrinsic, distortion, gyro bias, extrinsic and temporal calibration | A/P | MVP | CAL and calibrated-session replay | PLANNED |
| REQ-04 | WP2 quaternion orientation, rotation-only smoothing and bounded crop | A/P | MVP | QUAT, CPU-WARP and edge behavior | PLANNED |
| REQ-05 | WP2 EGL/OpenGL ES warping on Pi | A/P | MVP | GPU-WARP with verified renderer and CPU comparison | BLOCKED |
| REQ-06 | WP3 hardware H.264 and muxed stabilized video | A/P | MVP | ENC-HW with GPU-processed input and decoded output | BLOCKED |
| REQ-07 | Complete real-time handheld stabilization at initial 720p30 target | A/P | MVP | PIPELINE and SUSTAIN measured on Pi | BLOCKED |
| REQ-08 | WP3 reproducible comparison of raw and stabilized video | A/P | MVP | EVAL and English report | PLANNED |
| REQ-09 | Use two modeling languages, UML and SystemC | A/P | MVP | Review UML and SystemC deliverables. TOOL-SC is toolchain smoke only. | PLANNED |
| REQ-10 | Preview, toggle, smoothing strength and basic live statistics | P | Target | Demonstrate controls and verify fallback behavior | PLANNED |
| REQ-11 | Feature-based OpenCV baseline | P | Target | EVAL with shared source and settings recorded | PLANNED |
| REQ-12 | Independent local demonstration network | P | Target | NET-DEMO with upstream disconnected | UNVERIFIED |
| REQ-13 | Mesh rolling shutter, zero-copy DMA-BUF, adaptive smoothing, dynamic crop, higher resolution and multimedia extensions | P | Stretch | Optional scoped tests after MVP | PLANNED |
