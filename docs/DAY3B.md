# Phase 3B experimental streaming roll protocol

The accepted Phase 3A Prototype V1 checkpoint is `32e461dadf80f04113a6762410953aae4955c584`. The Technical Lead accepted 43.304742% rotation RMS reduction on the independent 540p30 recording. The accepted orientation is 0°, with a 1920×1080 10-bit sensor mode and scaler crop (688, 700, 1920, 1080). The provisional signed axis is `[-0.004940895362224063, 0.9907106331189315, -0.13589712645272145]` in IMU coordinates and the effective offset is −1,000,000 ns. The near-peak range is [−15,000,000, 13,000,000] ns, absolute correlation is 0.9974478355 and dominant-axis energy fraction is 0.9754835406. Keep the mount fixed and the fan off. Revisit physical calibration after evidence of a configuration change or a failed calibration gate.

## Roadmap and acceptance

| Task | State and gate |
| --- | --- |
| D3B-B01 streaming | PASS on host. Bounded roll streaming, timestamp support, segment recovery and Phase 3A smoothing parity. |
| D3B-B02 recorded replay | PASS on host. Sealed held-out recording, exact lineage, CPU trajectory and warp parity, and independent visual metrics. |
| D3B-B03 native GPU replay | PASS on the Pi. Recorded-data parity and unpaced/recorded-timestamp-paced trials accepted. [Closeout](../reports/handoff/D3B-B03-CLOSE.md) |
| D3B-B04 experimental live roll | B04.1, formal native B04.2 and 60-second stationary screen PASS. The historical B04.2 FAIL is preserved. Native raw timing PASS at −3 ms. Matched live GPU timing and native B04.3 remain blocked pending the stationary control pair and Technical Lead review. [Native GPU protocol](../reports/handoff/D3B-NATIVE-GPU-001.md) |
| D3B-B05 HDMI | PLANNED. Processed diagnostic, stabilized and RAW/STABILIZED preview, operator controls, preview drops and independent physical display confirmation. |
| D3B-B06 live recording | PLANNED. Hardware H.264 from the processed output, equal-crop paired evidence with common source IDs, timing, encoder cadence, memory and thermal accounting. |
| D3B-B07 latency | PLANNED after the reference passes. Compare a separately labelled 5-frame lookahead at unchanged strength and crop against 15 frames. |
| D3B-B08 720p30 | PLANNED after 540p correctness and performance. Review camera geometry and timing equivalence or prepare an explicit new calibration verification. |

Live reference targets are approximately 30 measured processed FPS, ≤5% invalid area per frame, ≥15% roll RMS reduction on a fresh held-out physical recording, complete accounting, bounded memory, verified H.264, operator-confirmed processed HDMI, no new throttle/undervoltage flags and a temperature below 70 °C. Callback-to-submission and physical display latency require their own measurements.

## Streaming and gap policy

`RollStream` accepts camera frames and gyroscope observations on a consumer thread, using original nanoseconds on CLOCK_BOOTTIME. It maps `camera_ns = ready_ns + offset_ns` and integrates the projected bias-corrected roll rate with the existing world-to-camera step. The newest mapped IMU timestamp must reach the requested camera time. Valid pose brackets must belong to one continuous segment. Exact timestamps at a segment endpoint require a neighboring valid observation in that segment. The two samples used for interpolation are never separated by 10 ms or more.

A gap at or above 10 ms, an invalid observation or a discontinuous IMU sample ID breaks pose support. The next valid segment starts from identity, with no unknown rotation propagated across the break. Frames inside unsupported time are marked invalid. A delayed frame with evicted support, a frame before support, and a frame still waiting for IMU at end-of-input also receive distinct invalid reasons. Frames within previously retained valid brackets can still resolve when camera delivery is delayed. Each break in frame support drains the old clipped smoothing tail and starts a new smoothing window at recovery. The last supported window also drains on shutdown. The frame queue drops newest on overflow. A drop is recorded immediately and can precede earlier pending stabilized outcomes in the ledger. Emitted video frames keep source order. Bypass is an explicit accounting category with count zero in this replay.

The aggregate waiting and smoothing queues retain at most 24 frames. The IMU history retains at most 192 poses, typically about 0.96 s at 200 Hz. Smoothing uses at most 15 past poses and 16 pending poses including the current pose. The sink consumes borrowed frame references synchronously. Input frame planes account for at most 35.6 MiB in packed 540p BGR replay, or 47.5 MiB for BGRX at the same capacity, excluding the decoder, renderer and outer acquisition queues. The accepted streaming replay peaked at 16 frames and 192 IMU poses. The bounded core never precomputes the complete trajectory. The fixed, 600-frame replay audit additionally retains reference poses, numeric metadata and stage-duration samples to compute parity and percentiles.

## Recorded replay

The CLI revalidates acquisition and analysis manifests, same-session and independent-session relationships, orientation proof, stationary validation links, source revisions, camera signature, fit hash and offline reference. The event driver merges original camera callback observations with IMU burst read-completion timestamps to reproduce availability order, breaking ties with the IMU event first. Pose matching uses camera sensor timestamps and IMU data-ready timestamps. Container PTS labels the decoded frame order only. The replays use the frozen 15-frame lookahead, 0.85 strength and 1.15× crop, with no refit or tuning on the held-out workset.

CPU parity requires exact source ID, sensor timestamp and output PTS, a sign-invariant quaternion L2 error ≤1e−12 and a source-to-output homography maximum absolute coefficient error ≤1e−9. The encoded CPU outputs are re-decoded for the same-crop motion comparison. Cross-host metric budgets are 0.002°/frame RMS, 0.03 px feature RMS and 0.5 percentage points of reduction. These budgets accommodate the observed Phase 3A software media/tracking differences while preserving the 15% physical-quality gate. Direct same-host trajectory and homography checks use the separate strict numerical tolerances.

V3D is required on the Pi. The native parity run applies the same streaming requests to OpenCV and GLES. Day 2 gates are per-frame common valid-channel MAE ≤0.75, P99 ≤4, max ≤12, mask agreement ≥99.99% and black invalid pixels. Existing synthetic geometry checks additionally require ≤0.35 px marker disagreement and exact identity. Both throughput runs measure actual completed synchronous warp calls. The paced run replays recorded arrivals at 1× after a common clock origin and requires ≥29.7 steady output FPS, excluding EOF drain. Report native upload/draw CPU submission time and synchronized readback separately. Throughput runs omit CPU comparison, video encoding and preview. Measured cadence is therefore for recorded GPU replay. The 15-frame lookahead represents about 500 ms of buffering at 30 FPS, with additional IMU availability time as needed.

See the [operator handoff](../reports/handoff/D3B-B03.md) for the first command. After its review, use the same `work` and `runs` variables in the deployed Pi directory to run the two timing trials separately.

```bash
EGL_PLATFORM=surfaceless python3 -m embedded_video_stabilizer.day3b gpu-unpaced "$work" "$out/unpaced" "${runs[@]}" --library build/day3b/libevs_gpu.so
EGL_PLATFORM=surfaceless python3 -m embedded_video_stabilizer.day3b gpu-paced "$work" "$out/paced" "${runs[@]}" --library build/day3b/libevs_gpu.so
python3 scripts/package_day3b_evidence.py "$out/share" "$out/parity" "$out/unpaced" "$out/paced"
```

A replay writes `experiment.json`, `metrics.json`, `frames.csv`, `imu-gaps.csv` and `SHA256SUMS`. The CPU path also keeps private local MP4s. GPU parity stores synthetic marker checks under `geometry/`. A reported acceptance failure is sealed for review. Execution errors before sealing leave the original workset intact and report the failure on the terminal. The packager verifies the sealed runs and copies only allowlisted numeric summaries and derived timing ledgers. Footage, snapshots, raw sensor logs and synthetic images remain outside that package.
