# Raspberry Pi and rig evidence

December 12 and 14, 2026 (ICT). Component observations are attributed to the operator. D0-HW-001 independently checked the archived logs and CSVs on the host. The original Pi experiments were not rerun.

## Device and access

| Item | Operator-reported evidence |
| --- | --- |
| Board | Raspberry Pi 4 Model B Rev 1.5, four Cortex-A72 cores up to 1.8 GHz, 4 GB RAM (about 3.7 GiB visible), 64 GB microSD |
| OS | Raspberry Pi OS Lite, Debian Trixie ARM64, kernel 6.18.50+rpt-rpi-v8 |
| Power and cooling | Official 5.1 V / 3 A supply and passive heatsink case |
| Boot and access | Hostname raspberrypi, Wi-Fi autoconnect after reboot, SSH and sudo verified. Temporary boot recovery service disabled by operator. NTP synchronized, Asia/Ho_Chi_Minh. Cloud-init degraded done with recoverable warnings and no unresolved startup jobs observed. |
| Software inventory | Python 3.13.5, NumPy 2.2.4, OpenCV 4.10.0, PyOpenGL 3.1.9, smbus2 0.4.3, FFmpeg 7.1.6, CMake 3.31.6, Git 2.47.3. Picamera2 and libcamera imports passed. |

## Component results

- GPU context and shader readback PASS per operator. Broadcom V3D 4.2.14.0, Mesa 26.2.8, EGL 1.5, OpenGL ES 3.1. Surfaceless rendering passed a 1280×720 exact full-frame pixel check. The archived test source was available. Stabilization homography and its throughput remain UNVERIFIED.
- Standalone hardware encoder PASS. The archived FFmpeg log selects `h264_v4l2m2m` on `/dev/video11`, bcm2835-codec, bcm2835-codec-encode, multiplanar streaming. A synthetic 1280×720 30 FPS test encoded 150 frames at a 4 Mbps target in 0.960 s wall time (156.25 frames/s, FFmpeg 5.17×). Operator verified decode of all 150 frames. Advertised inputs include YUV420, NV12, RGB24 and RGBA-related formats. The rate measures this batch. Individual latency, processed-frame input and zero-copy remain UNVERIFIED.
- Camera capture PASS. Camera Module 2 V2.1, Sony IMX219, 3280×2464, 8 MP. JPEG capture verified by operator. Test video used 180° rotation, a 1920×1080 RAW sensor mode and 1280×720 YUV420/Rec709 output to H.264.
- Sustained camera/ISP/encoder capture PASS. All 3600 frames reportedly decoded without errors over approximately 120 s. Local relative PTS verification yielded 30.0057 FPS, mean 33.3270 ms, min/max 33.3160/33.3380 ms, std 0.0018 ms, P95 timing error 0.0093 ms, zero non-monotonic intervals and zero gaps above 50 ms. Archived thermal samples were 34.0–36.5 °C with flags 0x0. Relative millisecond PTS determine the observed cadence even when raw H.264 advertises `r_frame_rate=60/1`. Absolute camera timestamp semantics and a Camera–IMU mapping remain UNVERIFIED.

## Selected IMU

MPU6050 GY-521 on I2C bus 1 at 0x68, WHO_AM_I register 0x75 returning 0x68. The operator used four female-to-female jumpers with 3.3 V power and logic. SMPLRT_DIV=4 and DLPF_CFG=3 give a nominal 200 Hz and 42 Hz gyro bandwidth. Ranges are ±500 °/s at 65.5 LSB/(°/s) and ±2g at 16384 LSB/g. The acquisition test stamps CLOCK_BOOTTIME in integer nanoseconds after a data-ready poll and before a 14-byte burst (mean about 3.2–4.0 ms). This timestamp observes the host polling/read boundary. Exact sensor acquisition times, undetected sample loss and concurrent behavior remain UNVERIFIED.

| Local CSV | Physical interpretation | Samples | Hz | Interval std (ms) | Max (ms) |
| --- | --- | ---: | ---: | ---: | ---: |
| imu_stationary_20261214_203340.csv | Stationary baseline, negative Z | 2920 | 194.64 | 0.1250 | 7.1274 |
| imu_motion_20261214_203423.csv | Stationary despite filename | 2923 | 194.88 | 0.1359 | 7.2022 |
| imu_motion_20261214_203647.csv | Valid motion on three axes | 2923 | 194.84 | 0.1355 | 7.2409 |
| imu_stationary_flipped_20261214_204032.csv | Stationary repeat, same orientation as baseline | 2947 | 196.44 | 0.0949 | 6.1538 |
| imu_stationary_positive_z_20261214_204458.csv | Opposite Z orientation | 2918 | 194.54 | 0.0948 | 7.1975 |

All five CSVs have zero non-monotonic intervals and zero gaps above 10 ms. The sole motion log names the valid later CSV and may have overwritten an earlier log. Both CSVs and the original logs remain local. Baseline bias was `[-0.04797839, 0.05577489, -0.01428969]` rad/s and stationary repeat was `[-0.04832836, 0.05592692, -0.01445552]` rad/s. Baseline gyro noise std was `[0.07180008, 0.06001206, 0.04512963]` °/s. Valid motion maxima after bias correction were approximately 31.63, 20.50 and 43.26 °/s. The manually placed negative and positive Z poses yielded about −1.225g and +0.799g. The preliminary offset and scale are −0.213g and 1.012. The gyro MVP uses a reusable bias estimator and session calibration.

## Remaining dependencies

- BLOCKED — Rigid camera–IMU mount (bracket ordered), extrinsic and motion-based temporal calibration, real stabilization quality. Independent captures represent separate experiments.
- UNVERIFIED — Concurrent acquisition, sensor time semantics, production homography, GPU-processed hardware H.264, sustained integrated performance and demo hotspot/Ethernet. Day 2 component integration may proceed while the mount is pending.
- Power down before attaching ribbon or GPIO wiring. Keep private device details and raw logs local. Use [D0-HW-001](../reports/handoff/D0-HW-001.md) for provenance.

## Day 2 Pi runtime evidence

Day 2 verified the same Pi 4 Rev 1.5 over strict host-key SSH, Debian ARM64, GCC 14.2.0, CMake 3.31.6 and Python 3.13.5. Native building used a local SDK extracted from the authorized Debian development packages and linked to the installed runtime. The Pi was not upgraded. The installed stack provided libcamera v0.8.0+rpt20261104, EGL 1.5, OpenGL ES 3.1 with Mesa 26.2.8 and V3D 4.2.14.0. See [environment handoff](../reports/handoff/D2-ENV-001.md).

- IMX219 capture negotiated 640×360, 960×540 and 1280×720 XRGB8888 at approximately 30.0059 FPS with sensor mode 1920×1080 RAW. Observed strides were 2560, 3840 and 5120 bytes. All three independent 150-frame tests passed. [Camera handoff](../reports/handoff/D2-ACQ-001.md)
- MPU6050 independent acquisition measured 200.03 Hz plus a successful stationary bias window. The 360p concurrent bypass measured 200.00 Hz across the camera observation window. Timestamp semantics and remaining physical alignment limitations are documented. [IMU handoff](../reports/handoff/D2-ACQ-002.md) · [Concurrent handoff](../reports/handoff/D2-SYNC-001.md)
- V3D executed the homography shader and 24 numerical comparisons passed. V4L2 M2M `/dev/video11` received converted GPU-processed frames at all three sizes. Each 30-frame marker clip decoded exactly and confirmed the intended moved image content. [GPU handoff](../reports/handoff/D2-GPU-002.md) · [Encoder handoff](../reports/handoff/D2-ENC-001.md)
- Both HDMI connectors reported disconnected and the operator intentionally deferred physical display and preview-enabled benchmarking. Preview status is SKIPPED for this session.

## Day 3B recorded V3D replay

The operator's accepted Raspberry Pi 4 replay at `34d6fd8` used V3D 4.2.14.0, EGL 1.5 and OpenGL ES 3.1. The ARM64 build and three native CTests passed. Recorded parity covered 600/600 frames, eight synthetic geometry cases and 100% valid-mask agreement. Paced processing reached 30.0069 steady FPS. Start and end throttle observations were `0x0`. The experiment exercised prerecorded inputs with the native warp. B04 will verify concurrent live acquisition and gyro-directed V3D processing separately. [B03 evidence closeout](../reports/handoff/D3B-B03-CLOSE.md)

## HDMI evidence for native Experimental Live Roll

At the previously tested native live checkpoint `3bc8010`, the operator reported RAW and STABILIZED panels visible on an enabled HDMI-A-2 output with a 1920×1080 mode and Pi FFplay 7.1.6. The stationary preview workload failed the software pipe gate at 104/600 frames. GPU processing retained 600/600 frames. Motion smoothness and display latency remain unverified. [Evidence and next operator check](../reports/handoff/D3B-HDMI-001.md)

## Day 3C accepted Prototype V1 camera geometry

The operator accepted C01 on the Pi. Strict SSH verification matched all five validation payloads. The sealed model records the 0° transform, 960×540 XRGB8888 main stream with 3840-byte stride, 1920×1080 10-bit sensor mode and ScalerCrop (688, 700, 1920, 1080). Holdout RMS was 0.2657297 px. C02 uses this camera signature and the established native MPU6050 path. C02 concurrent acquisition, rigid rotational extrinsics and effective time offset remain UNVERIFIED pending the operator experiment. [C01 seal and C02 protocol](DAY3C_C02.md)

## Day 3C camera shutter qualification

Strict SSH verification matched all 15 payloads in the camera-only C02 shutter trial seal `06968142f5c529481fe4592f018edcb73c041a0c5c520a409066b8c6649eaf70`. The fixed arm reported 8998 µs on all 330 frames and detected 240/240 motion frames, with no consecutive losses. The auto arm detected 127/240 and its longest loss was 14 frames. The 28-second concurrent camera/IMU capture using the new fixed profile remains UNVERIFIED on Pi. [Shutter evidence and capture handoff](../reports/handoff/D3C-C02-FIXED-CAPTURE.md)

## Experimental live XYZ over Ethernet

A fresh Pi 4 deployment ran the real IMX219 and MPU6050 together, using the C01 signature and 8998 µs exposure with a fresh stationary bias. V3D 4.2.14.0 rendered the stabilized panel and FFmpeg used the bcm2835 H.264 encoder on `/dev/video11`. The laptop received and strictly decoded all 414 sent frames in the final paired trial. Each decoded RAW/STABILIZED pair carried the same source ID. The 420-frame camera acquisition had zero sequence drops. Ten IMU intervals met or exceeded 10 ms, with a maximum of 13.150 ms. Six frames lacked supported poses, and steady laptop decode reached 29.546 fps. Thermal flags stayed at `0x0`. C02 remains FAIL. [Live evidence and commands](../reports/handoff/D3C-EXPERIMENTAL-XYZ-LIVE.md)

## Standalone C++ XYZ stationary Ethernet test

The Pi 4 Model B Rev 1.5 operated its native libcamera IMX219 and MPU6050 worker concurrently at 960×540/30 FPS with the sealed C01 camera signature. The portable C++ runtime used V3D 4.2.14.0 for the warp and FFmpeg H.264 V4L2 M2M on bcm2835-codec `/dev/video11`. In the 30-second stationary trial, 900 camera frames reached the laptop, the two TS captures matched byte-for-byte, and decoded source IDs matched all 900 ledger rows. There were zero camera sequence drops, zero pose-invalid frames and zero active IMU intervals of 10 ms or more. Throttle flags remained `0x0`. This test covers stationary hardware operation. [Native runtime handoff](../reports/handoff/XYZ-CPP-RUNTIME.md)

## Standalone C++ XYZ paired live

The revised paired compositor passed a stationary 30-second Pi 4 Ethernet run at 1920×540/30 FPS with V3D 4.2.14.0, libyuv and hardware H.264 on `/dev/video11`. The receiver decoded 900/900 frames with both source IDs intact and an exact sender/receiver TS match. Fifteen active IMU intervals reached 10 ms. Every camera frame still had pose support, and the FIFO returned to steady depth after clipped-window bursts. The matched stabilized regression decoded all 900 at 960×540/30 FPS. Physical moving-rig presentation is UNVERIFIED. [Paired measurements](../reports/handoff/XYZ-CPP-PAIRED.md)

The shared IMU-transition fix passed separate stationary 30-second paired and stabilized Ethernet trials on Pi 4. Both retained all 900 source IDs at 30 FPS with exact sender/receiver TS matches, V3D 4.2.14.0, libyuv and bcm2835 H.264 on `/dev/video11`. The paired trial logged seven active IMU gaps with zero invalid or dropped frames. Each render FIFO peaked at 15/33. Throttling stayed at `0x0`. Moving-rig validation of the trial remains UNVERIFIED. [Trial deploy and verification](../reports/handoff/XYZ-CPP-PAIRED-JUMP.md#trial-deployment)

The fixed per-panel crop passed fresh stationary paired and stabilized 30-second Ethernet runs at the same resolutions and hardware settings. Both decoded 900/900 with correct IDs, exact TS matches and no render overflow. Paired median composition was 4.82 ms before the crop and 4.78 ms after. Steady P95 render wait was 0.093 and 0.095 ms, respectively. The after run also recorded more IMU cuts, which caused temporary queues during segment drains. The maximum FIFO depth remained 15/33. [Paired-crop timing and motion replay](../reports/handoff/XYZ-CPP-PAIRED-CROP.md)
