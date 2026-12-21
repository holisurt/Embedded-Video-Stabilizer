# Project context

## Assignment and team

Embedded Multimedia Systems, Hanoi University of Science and Technology, semester 20261. Project 16 is **Embedded Video Stabilizer**. Team members are Ha Trung Dung, Pham Huy Hoang and Ha Duyen Hung. Submission name is `Project16_EmbeddedVideoStabilizer_HaTrungDung_PhamHuyHoang_HaDuyenHung`.

Ha Duyen Hung operates and purchases hardware, runs physical experiments and approves major decisions. ChatGPT coordinates architecture, planning, audits and reports. Codex implements, tests, maintains the repository and collects evidence. Academic reports and technical material use English, and communication with the operator uses Vietnamese. Project scope is handheld video stabilization.

This baseline uses the D0-INIT-001 handoff. The original context file `Project16_EmbeddedVideoStabilizer_CONTEXT.md` was absent at inspection. The original assignment PDF has not been independently checked. The working requirements are real-time handheld video stabilization using gyro data on a Raspberry Pi 4 or 5, camera and gyroscope or IMU, OpenGL ES, hardware H.264, and camera–IMU timestamp synchronization.

- WP1 aligns gyroscope and video timestamps.
- WP2 smooths camera motion and warps frames on the GPU.
- WP3 encodes video and quantitatively compares raw and stabilized video.
- The minimum rig uses a rigidly attached IMU. Software deliverables include the pipeline, calibration tool and evaluation report. Use both UML and SystemC for academic modeling.

## Schedule and scope

At handoff there were approximately four weeks before submission. The operator intends three focused implementation days after hardware preparation. Day 0 establishes a reproducible baseline. Entry and exit criteria for the provisional sprint are in [ROADMAP.md](ROADMAP.md).

MVP scope includes real camera and gyro acquisition, timestamp alignment, camera/IMU calibration, body-rate quaternion integration, rotation-only compensation, trajectory smoothing, OpenGL ES warping on the Pi, H.264 hardware encoding of processed frames, and reproducible comparison. Follow with preview, stabilization toggle, smoothing control, an OpenCV feature-based baseline, basic performance display and an independent demonstration network. Stretch work is rolling-shutter mesh correction, zero-copy DMA-BUF, adaptive smoothing, dynamic crop, larger resolutions and further multimedia features.

## Host baseline

The operator reported an ASUS TUF Gaming A16, Ubuntu 26.04.1 LTS, x86_64, about 14 GiB RAM and 58 GiB available storage. The reported stack was Python 3.14.4, NumPy 2.3.5, OpenCV 4.10.0, Git 2.53.0, GCC/G++ 15.2.0, CMake 4.2.3, SystemC 3.0.2, FFmpeg 8.0.1, Node 22.22.1 and npm 9.2.0. The historical Codex CLI 0.162.1 is superseded by the Day 0 observed 0.172.0. GitHub CLI is authenticated as holisurt. The shell tools and versions in the handoff report were rechecked during Day 0.

Historical user tests passed synthetic OpenCV/NumPy perspective warping at 1280×720, a five-frame SystemC simulation at 33.333 ms intervals, Codex authentication through ChatGPT, GitHub repo creation and remote setup, and Wi-Fi AP capability detection. The Day 0 handoff provides separate evidence from this run.

The integrated `wlp6s0` adapter advertises AP mode. The external Realtek `wlxccbabdb46ec4` adapter does not advertise it on the current driver. Proposed topology uses external Wi-Fi for upstream Internet and the integrated adapter as a private hotspot for the Pi. Ethernet is a fallback. Actual hotspot association and connectivity are unverified.

## Hardware baseline

The operator verified a Raspberry Pi 4 Model B Rev 1.5 with 4 GB RAM, Raspberry Pi OS Lite ARM64, official 5.1 V / 3 A power, Wi-Fi and SSH. The Camera Module 2 V2.1 sustained approximately 30 FPS at 720p through the camera/ISP/encoder path. MPU6050 GY-521 is selected at I2C bus 1, address 0x68, nominally 200 Hz. Standalone EGL/GLES shader execution and V4L2 M2M H.264 passed component checks. See [hardware evidence](docs/HARDWARE.md).

The camera and IMU are independently tested. The ordered mounting bracket is pending. Rigid-rig extrinsics, motion-based temporal calibration and real quality evaluation are BLOCKED. Day 2 verified concurrent acquisition, GPU warp and encoding of GPU-processed frames in headless diagnostic runs. Demo-network operation remains unverified.

## Engineering baseline

Use Python with NumPy/OpenCV for mathematical work, offline processing and calibration. Use Picamera2/libcamera for Pi acquisition, EGL/OpenGL ES for GPU processing, and V4L2 M2M or a verified equivalent for hardware H.264. Use FFmpeg or GStreamer for muxing where justified. Use C/C++ when needed for performance or hardware and C++17 for SystemC. Keep dependencies lightweight. [Architecture](docs/ARCHITECTURE.md) establishes coordinate, quaternion, calibration, dataset and clock conventions.

The initial profiles target 1280×720 at 30 FPS, fixed smoothing with 15 future frames (about 500 ms), crop zoom 1.15 and H.264 at 4 Mbps. The camera and IMU component-test settings are recorded separately from future production settings. Queue size, overflow policy and other defaults are engineering choices. Real calibration fields are unset, and platform capabilities are measured separately from configurations. See [decision records](docs/DECISIONS.md) for what is accepted, proposed, pending and superseded.

The public GitHub repository is `holisurt/Embedded-Video-Stabilizer` with remote `origin` and intended branch `main`. Before initialization it had no commits or remote refs.

## Day 2 pre-rig boundary

The operator approved Python, C++17 and GLSL, with SystemC for modeling. The implemented pre-rig modes cover matched synthetic replay, live acquisition bypass and a labeled live diagnostic warp. The 360p30, 540p30 and 720p30 profiles use provisional bitrates of 1, 2 and 4 Mbps. The calibrated live mode remains blocked pending a rigid assembly and measured calibration. Pi V3D equivalence, concurrent capture and processed-frame H.264 have passed. The 720p30 headless path held 3600 frames for its 120-second diagnostic; the independent physical quality and HDMI paths remain outside those results. [Runtime and deployment](docs/DAY2_RUNTIME.md)

## Day 3 operator workflow

The operator selected cardboard Prototype V1 for the final academic prototype and confirmed the final 0° orientation with the fan off. The Technical Lead accepted the independent Phase 3A 540p30 offline roll result, with 43.304742% image rotation RMS reduction and zero invalid pixels. The roll axis and offset are provisional for this mount and camera signature. The Technical Lead supervises physical experiments and accepts results. The operator runs each device experiment. Codex prepares the software, host regression and offline evidence. [Phase 3A protocol](docs/DAY3_ROLL.md) · [Phase 3B roadmap](docs/DAY3B.md)
