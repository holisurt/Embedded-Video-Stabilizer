# TEMP-RIG-001 — Experimental optical-axis stabilization

This branch starts at Day 2++ `e50846b`. The temporary mount and the previously visible direct HDMI preview are operator observations. The experiment uses 960×540 at 30 FPS. Its provisional record has the distinct status `experimental_temporary_rig_roll_only`. The production live calibration guard is unchanged. This experiment leaves full Camera–IMU extrinsics, intrinsics, distortion and rolling shutter uncalibrated.

## Method

A 20-second calibration clip and a separate 20-second evaluation clip each include verified stationary startup bias. The camera uses the selected 0° or 180° transform consistently. The same camera/adapter clock origin is used within each take. The H.264 original keeps camera sequence, sensor timestamp, exposure, callback timestamp and CFR container PTS beside the raw gyro counts, ready and burst read timestamps. The recorded `SensorTimestamp` is libcamera metadata on CLOCK_BOOTTIME. Its effective relationship to feature motion is fitted against host data-ready observations. The fitted time offset includes sensor/readout, exposure and polling effects. It is session-specific and is not a measured hardware trigger offset. [Libcamera control reference](https://docs.libcamera.org/master/internal-api/namespacelibcamera_1_1controls.html)

Use the dominant direction of bias-corrected gyro motion in the calibration take. Require at least 80% of motion energy on that direction. Resolve its sign and the signed time offset from forward/backward feature tracks and partial-affine image rotation. The search is ±200 ms in 1 ms increments, uses common temporal coverage, and requires correlation at least 0.75 plus a distinct peak. The near-peak offset range is a sensitivity indicator.

All camera frames, IDs and PTS must be accounted for. Cut IMU continuity at invalid observations or intervals of 10 ms or more. Use the longest continuous covered camera window, with at least 70% of the original clip. Report the exact source-frame range and all frames excluded from the comparison. Quaternion integration, smoothing and CPU warp reuse the baseline modules. The axis projection reduces the input to camera-frame roll. Center of rotation is the approximate center pixel at (479.5, 269.5), with square-pixel geometry and no lens rectification. The approximation is limited to small roll angles, a static textured scene and little translation. Both outputs use 1.15× center crop. The experimental smoother uses 15 future frames and strength 0.85. All synchronously displayed pairs retain the same source frame and PTS.

Evaluation requires at least 75% common valid visual feature pairs, at least 0.08° raw RMS image rotation per frame, at least 15% reduction in that RMS, and at most 5% invalid output area in any frame. RMS also reports matched feature displacement. Input files and output videos remain ignored on the Pi. Metrics may be retrieved separately.

## Reproduction

```bash
./scripts/deploy_pi_day2.sh pi@raspberrypi.local --local-sdk
# Run in the printed Pi deployment directory.
export PYTHONPATH=src EVS_I420_BACKEND=libyuv
python3 -m embedded_video_stabilizer.temporary_rig preflight --rotate 180
python3 -u -m embedded_video_stabilizer.temporary_rig capture calibration outputs/roll-cal --rotate 180
python3 -m embedded_video_stabilizer.temporary_rig fit outputs/roll-cal outputs/roll-fit.json
python3 -u -m embedded_video_stabilizer.temporary_rig capture evaluation outputs/roll-eval --rotate 180
python3 -m embedded_video_stabilizer.temporary_rig evaluate outputs/roll-eval outputs/roll-fit.json outputs/roll-result
python3 -m embedded_video_stabilizer.temporary_rig play outputs/roll-result --device-index 1
```

Status is IN_PROGRESS pending the operator-coordinated recordings and display check.
