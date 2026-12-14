# Architecture decisions

Accepted describes a baseline engineering decision. Proposed decisions await measurements or review. Pending decisions need physical evidence or operator approval. Superseded records retain the old state.

| Decision | Status | Rationale and validation |
| --- | --- | --- |
| ADR-01 Raspberry Pi 4 target | Accepted | The board is available and fits the working requirements. Rev 1.5, 4 GB and Raspberry Pi OS Lite ARM64 confirmed by the operator. |
| ADR-02 Camera Module 2 V2.1 | Accepted | IMX219 capture and relative PTS cadence verified. Absolute acquisition timestamp semantics remain open. |
| ADR-03 Rotation-only MVP | Accepted | Scope fits the short sprint and gyro measurements. Document translation, parallax and rolling-shutter limitations in evaluation. |
| ADR-04 Offline-first development | Accepted | Use deterministic synthetic inputs and replay, with NumPy/OpenCV numerical reference independent of Pi hardware. |
| ADR-05 EGL/OpenGL ES backend | Accepted | The Pi backend must provide a real OpenGL ES context. V3D shader and readback passed component testing. Homography equivalence and throughput remain open. ModernGL has no role in the baseline. |
| ADR-06 Hardware H.264 | Accepted | The standalone V4L2 M2M path passed on /dev/video11. Require verification for GPU-processed frames and record encoder/device evidence. FFmpeg or GStreamer may handle muxing. |
| ADR-07 Fixed lookahead and crop | Proposed | Start at 720p30, 15 future frames, strength 0.5, 1.15 crop zoom, capacity 24, explicit black border and 4 Mbps. Measure latency, memory, crop and sustained throughput before tuning. |
| ADR-08 IMU selection | Accepted | MPU6050 GY-521 selected on I2C bus 1 at 0x68, nominal 200 Hz. ICM-42688-P remains an alternative profile. Concurrent acquisition requires separate verification. |
| ADR-09 SystemC timing modeling | Accepted | Use SystemC with C++17 for timing and concurrency. The five-frame example validates the toolchain. Develop the product model and UML deliverables during implementation. |
| ADR-10 Independent demo network | Proposed | Integrated Wi-Fi advertises AP mode, and external Wi-Fi is the proposed upstream. Test Pi connectivity without upstream and retain Ethernet as a fallback. |
| ADR-11 Prior DietPi image | Superseded | Raspberry Pi OS Lite ARM64 boot and access verified by operator. |
| ADR-12 Day 1 timestamp handling | Accepted | Require comparable clock scale and epoch, explicit event and quality, constant signed offset and strict ordered coverage. Integrate endpoint mean body rates natively before frame-time SLERP. Preserve references for later drift investigation. |
| ADR-13 Day 1 CPU geometry | Accepted | Hemisphere-aligned quaternion component mean in a clipped symmetric frame window, blended by SLERP. Use explicitly rectified pinhole input, a forward request with centered zoom and inverse CPU sampling with an exposed valid mask. |
| ADR-14 Day 1 offline recording | Accepted | Version 1 replay requires per-frame CFR container lineage and independently preserved sensor timestamps. Use labeled software MP4 for offline evidence and publish completed new directories. Quantitative acceptance uses synchronized synthetic ground truth and an image marker on crop-matched decoded video. |
| ADR-15 Hybrid Day 2 runtime | Accepted | Retain Day 1 numerical methods and orchestration in Python. Use a narrow C ABI and caller-provided planes for persistent C++17 EGL/GLES3 shader processing. Start with explicit copies and persistent V4L2 M2M FFmpeg. Keep SystemC dedicated to modeling. |
| ADR-16 Pre-rig mode guard | Accepted | Synthetic replay uses only its matching synthetic calibration. Live bypass and labeled diagnostic translation exercise separate camera/IMU devices. The calibrated live mode is disabled until a future rigid-rig task. |
| ADR-17 Multi-resolution profiles | Accepted | 640×360, 960×540 and 1280×720 at 30 FPS. Provisional 1, 2 and 4 Mbps bitrates, respectively. Emit actual stream geometry and require calibration provenance specific to the image coordinates. |
| ADR-18 IMU continuity and recorder ownership | Accepted | Use host observations and explicit loss accounting. Measured replay stops on intervals at or above 10 ms. Keep diagnostic video independent of the reported continuity target. Move CSV writes off the acquisition lane with a fixed batch queue and fail explicitly on overflow or I/O error. Keep the thread acquisition implementation after comparing the isolated-process candidate. |
| ADR-18 Explicit libyuv I420 option | Accepted | Preserve OpenCV as the encoder conversion default. An explicit `EVS_I420_BACKEND=libyuv` uses the Pi's existing library, with verified I420 layout, marker and decoded replay quality. |
| ADR-19 Keep client-memory GLES readback | Accepted | Mapped PBO regression in paired Pi trials exceeded the gain from an additional fenced slot. The experimental build is separate, and release rendering keeps direct readback, exact texels and valid-mask behavior. |
