# XYZ C++ paired-live throughput

## Diagnosis

The original operator bundle `/home/pi/project16-xyz-cpp/live.5GjL4n/sender` was preserved. At the overflow it contained 269 camera acquisitions and 234 submissions, with no tail flush. The matched stationary reproduction on base `0f6f1be0e02f981f79fddc482768ac6486400217` also exited with a live render queue overflow. Camera captured 354 frames in 11.76 s of sensor time and the ledger recorded 319 encoder submissions. The interrupted receiver TS decoded 317 frames. The matched STABILIZED control completed 900/900.

Before failure, the paired render lane took 34.27 ms median (35.43 ms mean) excluding its queue wait on fully supported temporal windows. Camera input arrived every 33.33 ms. Median queue wait across 50-frame blocks climbed from 89 to 656 ms. The paired compositor spent 12.17 ms median, compared with 1.30 ms in the stabilized control. Warp/readback took 17.17/11.58 ms and the encoder pipe write took 2.54 ms in paired mode. A few ≥10 ms IMU gaps also caused clipped-window bursts. The sustained service deficit and increasing wait were present during streaming with the rig stationary.

An OpenCV fixed-map remap removed the overflow in an intermediate trial and delivered 897/900 frames. Its median render service was 32.64 ms, P95 41.60 ms. Sixteen IMU gaps were logged and three frames lacked an observationally supported pose. This trial missed the 900-frame gate and is retained in the evidence.

## Change

The RAW center crop is a fixed inverse mapping across the entire run. `native/xyz/raw_crop.cpp` precomputes its two axis tables and directly writes the left BGRA panel with OpenCV-compatible 1/32-pixel bilinear weights. ARM64 NEON blends two BGRA pixels at a time on Pi and the portable path uses the same integer weights and rounding. The same rectified source and decision metadata still feed both panels. The right-panel V3D warp, libyuv and hardware H.264 path, frame geometry, timing profile and 33-decision queue capacity retain their previous settings. `native/xyz/render.cpp` records the FIFO depth immediately before dequeue and adds source ID and phase to overflow errors.

The new `xyz_raw_crop_contract` CTest compares random BGRA frames with the original `warpPerspective` for four zooms, including the pinned 1.24× setting and unit zoom at the border. It checks the adjacent panel for accidental writes. Host paired replay of the sealed V2 retry capture retained 840/840 frames and both panel IDs. The old and new decoded frame checksums, pose and homography ledgers agreed exactly. The sealed motion includes roll, pitch, yaw and coordinated XYZ. Paced paired replay of that seal on Pi also decoded 840/840 frames at 1920×540/30 FPS with matching panel IDs, V3D, libyuv and hardware H.264.

## Hardware verification

Six CTests passed on laptop and Pi, including the unchanged shader/IMU tests and the new crop test. The matched live trials used the same 960×540 per panel, 30 FPS, +18 ms offset, ±15 lookahead frames, 1.24× crop, libyuv, V3D 4.2.14.0 and bcm2835 H.264 on `/dev/video11`. Throttle flags remained `0x0`.

| Pi stationary trial | Captured / submitted / decoded | Steady samples | Submission Hz | Queue wait median / P95 (ms) | Sensor-to-pipe median / P95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Paired before, FAIL after 11.76 s | 354 / 319 / 317 | 242 | 28.116 | 354.45 / 625.99 | 945.13 / 1216.76 |
| Paired fixed, PASS, 1920×540 | 900 / 900 / 900 | 696 | 29.954 | 0.05 / 0.10 | 569.24 / 572.62 |
| Stabilized before, PASS, 960×540 | 900 / 900 / 900 | 885 | 30.016 | 0.05 / 0.07 | 560.78 / 561.88 |
| Stabilized fixed, PASS, 960×540 | 900 / 900 / 900 | 885 | 30.017 | 0.05 / 0.07 | 560.81 / 562.02 |

| Paired steady stage | Before median / P95 (ms) | Fixed median / P95 (ms) |
| --- | ---: | ---: |
| Render service | 34.27 / 46.97 | 21.89 / 24.76 |
| Warp including GPU readback | 17.17 / 19.38 | 12.08 / 14.05 |
| GPU readback within warp | 11.58 / 12.84 | 7.84 / 9.02 |
| Composition | 12.17 / 22.30 | 4.77 / 5.00 |
| libyuv I420 | 2.33 / 2.72 | 2.32 / 2.52 |
| Encoder pipe | 2.54 / 3.11 | 2.71 / 2.97 |
| Inter-submission cadence | 34.41 / 47.52 | 33.35 / 35.67 |

The fixed paired run captured the full 30-second frame budget. Every H.264 frame contained two equal source IDs aligned to the single sender frame timestamp and output index. The transmitted and received TS had equal SHA-256 `358880e29b3b952c9ec0994f2ae5b0fec2a23ed912e4e28e78a88121a5f805cf`. Fixed stabilized also matched TS bytes and source IDs, with TS SHA-256 `3ae449fd68596a89e6f2f3b4292025132946bd913a69efd66470ac6997e14915`.

Fifteen active IMU gaps occurred in the fixed paired run, with a maximum spacing of 11.30 ms. All source frames still had support at their target timestamps. Gap and final-window drains briefly batched decisions, with a FIFO peak of 15. Steady blocks returned to depth one before dequeue. Across all 900 submissions, including drains, queue wait was 0.06 / 304.19 ms median / P95 and sensor-to-pipe was 569.12 / 571.71 ms. A clipped segment releases some decisions earlier, so queue wait during that burst does not translate directly into a corresponding sensor-to-pipe spike. Camera and render queue drops were zero. The stabilized comparison varied by 0.03 ms median and 0.14 ms P95 sensor-to-pipe across these two runs.

A second 30-second paired trial again delivered 900/900 with matching panel IDs and TS SHA-256 `f8063d77ec50008bb61060d0da96826410b7c0a018d295467b81f3aa78af39f3`. It had 11 active IMU gaps. Steady submission was 29.954 Hz, queue wait was 0.05 / 0.09 ms and sensor-to-pipe was 569.29 / 573.52 ms median / P95.

Queue wait is `render_start_ns - ready_ns`. Sensor-to-pipe latency is `submitted_ns - sensor_ns` on Pi CLOCK_BOOTTIME. Each steady summary uses submissions in the streaming phase with a full lookahead window. Submission frequency is computed on consecutive steady output indices, while the video is declared 30 FPS. V4L2/FFmpeg completion and receiver decode are checked separately. The Pi trials were unattended and stationary. Physical moving-rig presentation and display latency remain UNVERIFIED.

## Deployment and evidence

The fixed deploy is `/home/pi/project16-xyz-cpp-paired`. The runner, raw ledgers, partial failure evidence, traces and clips are under `/home/duyenhung/Project16-xyz-cpp/paired-fix` on the laptop. The original worktree, main, local tags, remote release refs and 52 files of the prior C++ deploy and operator bundles matched their pre-task state. The [runbook](../../docs/XYZ_CPP_RUNTIME.md#live-receiver-and-sender) gives the receiver, FFplay, sender and rollback commands.
