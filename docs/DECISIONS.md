# Architecture decisions

Accepted describes a baseline engineering decision. Proposed decisions await measurements or review. Pending decisions need physical evidence or operator approval. Superseded records retain the old state.

| Decision | Status | Rationale and validation |
| --- | --- | --- |
| ADR-01 Raspberry Pi 4 target | Accepted | The board is available and fits the working requirements. Verify board revision, RAM, OS and usable hardware before assigning capability. |
| ADR-02 Camera Module 2 V2.1 | Accepted | Physically available. Confirm detected sensor, usable modes and timestamp metadata before adopting a format. |
| ADR-03 Rotation-only MVP | Accepted | Scope fits the short sprint and gyro measurements. Document translation, parallax and rolling-shutter limitations in evaluation. |
| ADR-04 Offline-first development | Accepted | Use deterministic synthetic inputs and replay, with NumPy/OpenCV numerical reference independent of Pi hardware. |
| ADR-05 EGL/OpenGL ES backend | Accepted | The Pi backend must provide a real OpenGL ES context. Validate the renderer and comparison with the CPU reference. ModernGL has no role in the baseline. |
| ADR-06 Hardware H.264 | Accepted | V4L2 M2M is the first interface to probe. Require verification for GPU-processed frames and record encoder/device evidence. FFmpeg or GStreamer may handle muxing. |
| ADR-07 Fixed lookahead and crop | Proposed | Start at 720p30, 15 future frames, strength 0.5, 1.15 crop zoom, capacity 24, explicit black border and 4 Mbps. Measure latency, memory, crop and sustained throughput before tuning. |
| ADR-08 IMU selection | Pending | MPU6050 GY-521 over I2C at 200 Hz is the initial candidate. ICM-42688-P over SPI at 500 Hz is the alternative. Confirm purchase, exact breakout, bus and actual sample timing before implementing its driver. |
| ADR-09 SystemC timing modeling | Accepted | Use SystemC with C++17 for timing and concurrency. The five-frame example validates the toolchain. Develop the product model and UML deliverables during implementation. |
| ADR-10 Independent demo network | Proposed | Integrated Wi-Fi advertises AP mode, and external Wi-Fi is the proposed upstream. Test Pi connectivity without upstream and retain Ethernet as a fallback. |
| ADR-11 Prior DietPi image | Superseded | Raspberry Pi OS Lite 64-bit imaging was initiated. Boot and installation success remain unverified. |
