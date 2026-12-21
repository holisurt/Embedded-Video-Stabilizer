# D2X-CLOSE-001 — Day 2+ pre-rig handoff

The Day 2 hardware path is preserved. Python owns acquisition, pose processing, diagnostics and the FFmpeg process. A narrow C ABI calls the thread-affine C++17 EGL backend. GLSL performs inverse mapping and writes the valid-pixel alpha mask. The Pi uses the V3D GPU and `h264_v4l2m2m` on the `bcm2835-codec` device at `/dev/video11`. The explicit libyuv option changes BGRA-to-I420 conversion only. Default Balanced smoothing, capture geometry, H.264 bitrate and the live calibration guard are unchanged.

## Source and evidence

- Day 2 deployed baseline `daa69496e054c581aed22fd91ad74b085866f02b`. The delta to the Day 2 handoff `fffb8b6` was documentation only. The clean Day 2+ entry tree at `bcad97a` matched `fffb8b6`.
- Day 2+ A/B Release checkpoint `3c7d1c0435078d4e68689f32586fc0e78196620f`. The three-resolution benchmark uses `c7a2fcfe5bf21bd33ab9a8690fa774d8a09305df` in `project16-day2/run.n5dBC89M`. Checkpoint `5b52e07886f97ec4caac061ebcfa3401dde5b75c` replaces the duplicate post-capture decode. It changes video verification after the measured capture and GPU/encoder intervals. Each deployment manifest records the exact source archive.
- The accepted 900-second run and Python 3.13 final regression used `project16-day2/run.y7ac6XFp` at `5b52e07`. SHA-256 checks confirmed the original and final 30-second raw synthetic videos were byte-identical at each resolution.
- Pi 4 Model B Rev 1.5 ARM64 with Python 3.13.5, NumPy 2.2.4, OpenCV 4.10.0, Mesa 26.2.8, EGL 1.5, OpenGL ES 3.1 and FFmpeg 7.1.6. The comparison uses Release builds and the original profiles at 30 FPS and 1, 2 and 4 Mbps respectively. No OS upgrades or configuration edits were needed.
- Host evidence root `outputs/day2x/`. The immutable initial audit bundle is `day2_audit_bundle.tar.gz`. The final bundle `day2x_final_evidence.tar.gz` includes an allowlist and SHA-256 manifest. Both exclude live video. Pi output remains in the isolated deployment.

## Milestone evidence

| ID | Result and evidence |
| --- | --- |
| D2X-AUDIT-001 | PASS. Verified baseline provenance. Reproduced encoder subprocess leak on setup failure, zero-progress write, invalid lineage and native matrix/stride faults. See [audit register](D2X-AUDIT-001.md). |
| D2X-ALG-001 | PASS. Nine analytic fixture cases and 14 parameter settings. Max gyro reconstruction error approximately 0.041°. Three shortlisted settings checked on Pi at 360p. See [expanded evaluation](D2X-ALG-001.md). |
| D2X-NATIVE-001 | PASS. Native C ABI, shader/FBO partial setup cleanup, and Python failure paths. See [native verification](D2X-NATIVE-001.md). |
| D2X-IMU-001 | PASS. Ten stationary bias windows and one approximately 600-second drift capture. See [IMU evidence](D2X-IMU-001.md). |
| D2X-PROF-001 | PASS. Reproduced the main comparison workload at all three resolutions and separated CPU timing from a GPU hardware query. See [methods](D2X-PROF-001.md). |
| D2X-OPT-001 | PASS. Two controlled rounds. Retained opt-in libyuv and rejected the synchronous PBO path. See [A/B comparison](D2X-OPT-001.md). |
| D2X-STRESS-001 | PASS for video transport and final monitored run after correcting two recorded failures. A long IMU polling gap remains open. See [endurance evidence](D2X-STRESS-001.md). |
| D2X-CLOSE-001 | PASS for headless pre-rig software acceptance. The stretch performance targets remain unmet and motion-based calibration is BLOCKED. |

## Tests and acceptance gates

Host `./scripts/check_host.sh`, `./scripts/smoke_test_host.sh` and `./scripts/reproduce_day1.sh day2x-regression` each exited 0. The host passed 13 environment checks. Both the host and final Pi passed 39 unit and 9 integration tests and native CTest 3/3. Host ASan, UBSan and LeakSanitizer passed all three native tests with full leak detection in a permitted environment. The sandbox tracing conflict was independently reproduced and is recorded in [native verification](D2X-NATIVE-001.md). The host SystemC smoke and all three Day 1 synthetic scenarios passed. Tests cover invalid C inputs, context and thread ownership, repeated setup, malformed timestamps, encoder failure/backpressure, simulated storage and IMU read failure. Compare against the original pixel, quality and cadence gates in [testing](../../docs/TESTING.md).

The ten stationary windows passed with the original bias gate. The separate drift run captured 119966 samples at 199.9425 Hz with zero polling intervals over 10 ms. Sensor die temperature spanned 27.63–28.24 °C. The old rejection had heavy-tailed gyro rates with ordinary timing and read duration. The data does not identify whether movement or another transient caused it. The stationarity limit was preserved.

## Optimization conclusions

The 720p A/B comparison measured 33.14 → 34.09 FPS (+2.9%) for unpaced GPU+H.264 using the same 150-frame source. I420 conversion median fell from 2.514 to 1.757 ms (−30.1%). Actual H.264 output passed the marker and same-crop replay checks. The paired trial isolates the converter better than the sustained matrix. Single mapped PBO readback regressed from 13.81 to 19.31 ms and GPU+H.264 throughput from 33.14 to 28.36 FPS. Two fenced slots gave about 0.7% in a warp-only probe while adding occupancy. Neither PBO variant is enabled in the runtime.

On the Pi the independent draw-only `GL_EXT_disjoint_timer_query` control returned 180/180 valid samples, with a 6.522 ms median, 6.539 ms P95 and 6.550 ms P99. This measures identity shader draw in the probe. Synchronous readback includes waiting for queued GPU work and is not additive with this isolated draw time. Callback-to-pipe timing stops at encoder submission. Completion cadence is inferred from aggregate FFmpeg progress, since per-frame hardware completion is unavailable.

## Full three-resolution matrix

All 36 commands on `c7a2fcf` exited 0. Each cell shows original Day 2 → retained explicit libyuv, using steady processed FPS. Geometry-only GPU runs include decode, conversion and processing. The encoder variant also submits every GPU result. Paced replay uses the baseline 15-frame lookahead (500 ms). At 720p its overall 900-frame application wall time was 32.83 s, including 2.39 s initialization. Live transport figures have no smoothing lookahead.

| Workload | 360p | 540p | 720p |
| --- | ---: | ---: | ---: |
| CPU reference | 27.89 → 27.65 | 13.34 → 13.27 | 7.65 → 7.69 |
| GPU warp, unpaced | 178.72 → 167.76 | 81.87 → 85.25 | 50.39 → 47.77 |
| GPU plus H.264, unpaced | 119.35 → 119.88 | 56.11 → 57.28 | 32.45 → 33.37 |
| Synthetic stabilization, paced | 30.00 → 30.00 | 30.01 → 30.01 | 30.01 → 30.01 |
| Concurrent live bypass | 30.00 → 30.00 | 30.00 → 30.00 | 30.02 → 30.00 |
| Live diagnostic with H.264 | 30.01 → 30.00 | 30.03 → 30.01 | 30.05 → 30.02 |

| GPU plus H.264 | Reproduced Day 2 median, FPS | Final − Day 2 reported | Final − reproduced median |
| --- | ---: | ---: | ---: |
| 360p | 117.36 | +0.54 FPS (+0.45%) | +2.52 FPS (+2.15%) |
| 540p | 56.44 | +1.17 FPS (+2.09%) | +0.85 FPS (+1.50%) |
| 720p | 32.73 | +0.92 FPS (+2.82%) | +0.64 FPS (+1.95%) |

The reproduced medians use two 900-frame runs per resolution from `daa6949`, with each pair on the same preserved input. GPU-only has no color converter. In a separate adjacent old/new check with the preserved inputs, GPU-only measured 177.94/175.68 FPS at 360p, 84.48/85.65 at 540p and 47.91/50.13 at 720p. The direction of the 720p difference reversed, and the 360p gap shrank to 1.3%. These single controls do not establish a GPU gain or a systematic throughput regression. Complete absolute and percentage differences are stored in `outputs/day2x/final-pi/benchmark-comparison.csv`. Matrix capture and processing counts checked 900/900. Every encoded matrix workload decoded 900/900 with V3D and the hardware encoder. Sampled start/end temperatures were 44.3–48.7 °C with `0x0` flags. One polling interval above 10 ms was observed in the 720p live diagnostic. All live application queues reported zero drops.

CPU/GPU equivalence passed 24/24 with exact identity, minimum mask agreement 100%, worst valid pixel MAE 0.658, maximum P99 2, maximum error 7 and marker difference 0.0294 px. Hardware-encoded marker errors at 360p, 540p and 720p were 0.260, 0.451 and 0.317 px. The driver preserved visible dimensions with macroblock-aligned coded heights of 368, 544 and 720. All three paced replays passed the same-crop evaluation. They reduced angular jitter by 51.60%, reconstructed orientation within 0.00826° and reduced marker RMS by 47.83%, 46.71% and 50.14% respectively. The 720p replay processes an explicitly synthetic Camera–IMU pair.

The 720p diagnostic median readback was 13.67 ms and callback-to-submission P95 was 28.87 ms. The three stretch targets of 36 FPS unpaced, below 10 ms median readback and below 25 ms transport P95 were unmet. The requested bitrate stayed 4 Mbps at 720p. Measured hardware output varied with workload: Day 2 → retained libyuv was 9.02 → 8.09 Mbps for unpaced diagnostic replay, 5.98 → 5.96 Mbps for paced stabilization and 4.000 → 4.000 Mbps for live diagnostic. Thus these data include actual codec output differences alongside measured conversion costs.

## Sustained reliability

Ten start/stop cycles, two interrupt points and a deliberate overload passed with full frame accounting. The final 720p30 diagnostic captured, processed, submitted and strictly decoded 27000/27000 frames with zero camera sequence gaps or queue drops. All 27000 input IDs and camera timestamps matched their output indices and expected CFR PTS. Camera/processing/estimated encoding cadence was 30.0057/30.0063/30.0031 FPS, with 29.23 ms callback-to-submission P95. Watchdog exit was 0, peak temperature 56.0 °C, all power/thermal flags `0x0` and combined peak RSS 384388 KiB including decode. The first two attempts exposed avoidable IMU-summary retention and a duplicate post-capture video decode. Both defects were corrected at the source and both FAIL reports are preserved. The final video verification took approximately 105 seconds beyond workload capture and drain.

The accepted test recorded 179844 IMU observations at 199.8712 Hz and zero software queue drops. There were 11 polling intervals above 10 ms. The 440.18 ms maximum comprises a normal preceding burst read and a 438.38 ms wait until the next recorded observation. This remains a sampling reliability issue for future real gyro stabilization. See [stress and poll-gap details](D2X-STRESS-001.md).

## Reproduce the headless demonstration

Use a clean checkout and an already trusted SSH host key. The deploy script verifies the board and prints its new deployment directory. Use fresh output paths on the Pi. The profile is Target 720p30, using the existing Balanced stabilization settings when replaying the synthetic fixture. `LIVE_DIAGNOSTIC_WARP` labels the display image as uncalibrated and uses only a fixed translation.

```bash
./scripts/deploy_pi_day2.sh pi@raspberrypi.local --local-sdk
# In the printed deployment directory on the Pi:
export PYTHONPATH=src EVS_I420_BACKEND=libyuv
python3 -m embedded_video_stabilizer.hybrid --profile 720p encoder-marker outputs/demo-marker
./scripts/benchmark_pi_day2.sh demo-target 30 720p
python3 archive/pre-rig-performance/reliability_pi_day2x.py cycles outputs/demo-cycles
python3 archive/pre-rig-performance/reliability_pi_day2x.py sustain outputs/demo-endurance --seconds 900
```

Run `./scripts/benchmark_pi_day2.sh demo-all 30` for all sizes. Commands to reproduce the host regression, algorithm screening and A/B tests are in [Day 2+ reproduction](../../archive/pre-rig-performance/README.md).

## Remaining engineering boundary

- Keep the calibrated live guard in force. Real Camera–IMU extrinsics, physical motion-based clock calibration and real handheld stabilization quality are BLOCKED. Camera and MPU6050 were exercised concurrently without shared physical motion.
- For the next authorized assembly session, secure both devices to one rigid board, record their relative axes and the camera's configured 180° image orientation, provide CSI and jumper strain relief without sensor flex, and keep cooling unobstructed. Capture resolution-specific intrinsics/distortion, clock semantics and repeatable evidence before enabling calibrated live mode.
- The next software investigation is to correlate exceptional IMU polling gaps with I2C read intervals and system scheduling. Direct readback remains the largest image-pipeline cost. A narrowly scoped follow-up can measure direct encoder RGB format negotiation or owned camera-copy removal against the same decode, marker and quality gates.
- Physical HDMI and preview-enabled measurements are SKIPPED by direction. The monitored 30-minute run is optional and was not part of the acceptance gate.

**PRE-RIG INTEGRATION BOUNDARY REACHED**
