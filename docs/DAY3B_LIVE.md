# D3B-B04 experimental live roll protocol

For the approved native timing artifact and the current native GPU rollout, follow the [staged native GPU operator protocol](../reports/handoff/D3B-NATIVE-GPU-001.md). The older commands below retain their original scope and native motion restrictions.

B04.1 passed. The first B04.2 run completed 238/240 GPU warps and failed the zero-invalid-frame gate. Follow the [IMU timing investigation](../reports/handoff/D3B-B04-IMU-DIAG.md) before a controlled stationary retry. B04.3 awaits review of a passing B04.2.

The current checkpoint adds a fixed backend and GPU dispatch comparison plus a required stationary screening PASS before motion. Use the [FIX-001 handoff](../reports/handoff/D3B-B04-FIX-001.md) for current commands and predecessor evidence. The earlier commands below describe the original live experiment sequence.

Use the selected cardboard Prototype V1 with the mount unchanged and the fan off. The Phase 3A sealed fit is pinned by its manifest. It uses 960×540 at 30 FPS, 0° reported camera rotation, sensor mode 1920×1080 at 10 bit and scaler crop (688, 700, 1920, 1080). The provisional roll axis and effective offset come from that fit. The live run keeps −1,000,000 ns offset, 15 future frames, 0.85 strength, 1.15× crop, 24 streaming frames and 192 IMU poses. The full-calibration production guard remains active.

## Ownership and measurements

Picamera2's callback owns the borrowed DMA request until copying BGRX into the six-entry camera ingress queue. The established MPU6050 poll thread owns I²C and publishes to the 1,024-entry IMU queue. Both producers use bounded batched metadata writers. The main consumer thread owns `RollStream` and the thread-affine `NativeWarp` context. It reads both queues and submits synchronous GLES warps. Acquisition can continue while the GPU consumer blocks. Queue overflow drops the newest producer observation, with raw metadata logged and no silent retry. The stream also applies its own bounded drop-newest policy. The GPU returns borrowed BGRA storage with a valid mask in alpha. An optional synchronous callback receives that output and the original source frame, ID and timestamps. An asynchronous output consumer will need its own bounded copy policy. B04 installs neither an HDMI nor an H.264 sink.

Before camera work the V3D context opens and the thermal monitor checks current status. Each run validates fresh bias using the existing one-second warmup and 200 consecutive samples. Active negotiated camera rotation, main stream and sensor format are checked, and every observed frame must have the accepted crop. The mask and exact homography are recorded for each successful native call. Lens distortion and rolling shutter remain outside this roll approximation.

The stream integrates only within valid IMU segments. Readiness intervals at or above 10 ms, clipped observations or source ID holes break support. Unsupported frames are marked invalid and no pixel output is counted for them. A new segment starts from identity and smoothing is reset. Supported queued poses drain with clipped windows on normal shutdown. GPU, source and thermal failures release their resources and reconcile observed camera IDs as processed, invalid or dropped. Failed GPU calls count as invalid. Pending frames on abort are marked dropped with `run_aborted`. The pose stream separately counts warp requests, including a request that may later fail on the GPU. Recovery may show a visible jump in a future display path.

The clocks in `camera.csv`, `imu.csv` and `decisions.csv` retain original nanoseconds on CLOCK_BOOTTIME. The camera-observation-to-GPU-start and callback-to-GPU-completion measures include buffering and queue time. The span to the last camera pose admitted to the smoothing window is reported separately in sensor and callback time. The nominal steady algorithmic span is about 500 ms at 30 FPS. Tail spans shrink. Synchronous warp timing covers Python/native submission through readback. Native upload/draw are CPU submission intervals and readback includes synchronization. Report FPS from GPU completion timestamps before EOF drain. These are software measurements, with physical display latency reserved for a later experiment.

The thermal monitor samples at approximately one-second intervals, including start and end. At 70 °C, a current low-nibble throttle/voltage/frequency flag, a newly latched history flag, or failed telemetry, capture stops at the next consumer check. A synchronous native call already in flight must return before that lane can tear down. Temperature is a sampled maximum. The exact same saved frame IDs, camera/IMU timing, queue peaks, process RSS, CPU use, correction angles and masks remain available for review. The acquisition limit is 60 seconds for the initial sustained run.

## Staged experiments and gates

The [B04.1 handoff](../reports/handoff/D3B-B04.md) defines deployment and initial variables. Use a fresh output path at each stage. The operator runs each command after Technical Lead review of the previous experiment and provides an explicit local `READY`. The program validates the prior sealed PASS from the same executable revision, fit and native library for every stage after preflight.

| Experiment | Workload | Acceptance |
| --- | --- | --- |
| D3B-B04.1 | About 2 s fresh bias plus 15 consecutive camera observations. Stationary throughout. | V3D initializes, negotiated image signature and crop match the accepted fit, stationary bias passes, and probe omits GPU frame processing. Metadata-only disposition is counted as bypassed. |
| D3B-B04.2 | 8 s stationary live gyro/GPU. | Complete headless processing and applied roll correction ≤1° for the stationary run. |
| D3B-B04.3 | 12 s live gyro/GPU. Hold stationary for the first 3 s, roll gently at `BEGIN_GENTLE_ROLL` and hold still at `STOP_MOTION` near second 9. | Peak bias-corrected projected gyro ≥4°/s and a native output with ≥0.1° applied roll correction. |
| D3B-B04.4 | 60 s stationary live throughput after the short checks. | Complete headless processing and zero observed IMU intervals ≥10 ms throughout the camera callback window. |

All runs require consecutive camera sequence, ≥29.7 camera sensor FPS, frame intervals ≤50 ms, accounted IMU observations at 190–210 Hz on average, zero active IMU queue drops or clipping, and health within the temperature/flag limits. Live runs require exactly 240, 360 and 1800 GPU completions respectively, ≥29.7 steady completions/s, no invalid, bypassed or dropped frames and ≤5% invalid pixel area per processed frame. Short runs report observed IMU gaps separately with their frame consequences. The stationary bias limits remain per-axis gyro std ≤0.015 rad/s, gyro mean norm ≤0.35 rad/s, acceleration magnitude mean 0.65–1.35 g, std ≤0.08 g, and strictly increasing IMU intervals below 10 ms in the 200-observation window.

After review, reuse `work`, `out` and `runs` from the B04.1 handoff in the deployed Pi directory. Each command is independent and checks its predecessor.

```bash
python3 -u -m embedded_video_stabilizer.live_roll stationary "$work" "$out/stationary" "${runs[@]}" --prior "$out/preflight"
python3 -u -m embedded_video_stabilizer.live_roll roll "$work" "$out/roll" "${runs[@]}" --prior "$out/stationary"
python3 -u -m embedded_video_stabilizer.live_roll sustain "$work" "$out/sustain" "${runs[@]}" --prior "$out/roll"
```

These gates establish live execution, throughput and timing. Visual quality evaluation requires synchronized live raw and actually processed video in B06. HDMI, H.264, reduced lookahead, 720p and three-axis calibration remain later phases.
