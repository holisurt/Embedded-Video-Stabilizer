# D2-PERF-001 — Headless multi-resolution benchmarking

## Setup and method

Raspberry Pi 4 Model B Rev 1.5, ARM64, Python 3.13.5, NumPy 2.2.4, OpenCV 4.10.0, V3D 4.2.14.0, Mesa 26.2.8, EGL 1.5, GLES 3.1, FFmpeg 7.1.6, `/dev/video11` bcm2835-codec. The device ran committed source `daa69496e054c581aed22fd91ad74b085866f02b`. The three profiles retained 30 FPS, 200 Hz gyro target, 15-frame lookahead, strength 0.5, zoom 1.15 and a 24-plane frame budget. Bitrate settings were 1/2/4 Mbps. Headless measurements have no HDMI competitor.

Commands were `./scripts/benchmark_pi_day2.sh quick 5` on the initial fixed-texel revision, an optimized 720p replay retest, and `./scripts/benchmark_pi_day2.sh long 30` from the optimized deployment. The 30-second workloads use 900 input frames and paced live/synthetic runs. Offline CPU, GPU-only and GPU+encoder modes are unpaced and use the same input lengths. The synthetic steady estimate excludes the 15-frame EOF drain. Encoding cadence is estimated from FFmpeg progress frame counts on CLOCK_BOOTTIME. It does not provide individual HW encode completion timestamps. Stage CSV contains upload/draw submit, synchronized readback, decode, conversion, encoder pipe and host transport timing.

## Thirty-second results

All six benchmark workloads ran at all resolutions and passed their workload-specific checks. Processing rates below are steady distinct-frame rates, with the encoder progress estimate in parentheses when applicable. CPU and standalone GPU columns are unpaced performance measurements.

| Profile | CPU reference FPS | GPU-only FPS | GPU + H.264 FPS | Synthetic replay FPS | Concurrent bypass FPS | Live diagnostic FPS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 360p | 27.89 | 178.72 | 119.35 (119.37) | 30.00 (30.06) | 30.00 | 30.01 (29.96) |
| 540p | 13.34 | 81.87 | 56.11 (56.14) | 30.01 (30.06) | 30.00 | 30.03 (29.92) |
| 720p | 7.65 | 50.39 | 32.45 (32.45) | 30.01 (30.03) | 30.02 | 30.05 (29.95) |

Each GPU+encoder, synthetic replay and live diagnostic run strictly decoded 900 frames. Camera cadence was approximately 30.0058 FPS with zero sequence gaps and zero camera queue drops in the concurrent and diagnostic workloads. Synthetic pose resampling stayed within 0.008251° max and reduced angular jitter by 51.60% across the matrix. Crop-matched encoded marker residual improved 33.91%, 45.71% and 47.53% at the three sizes. All these synthetic warp outputs had zero invalid pixels.

| Profile | Live readback median | Callback-to-submission P50 / P95 / P99 | Live IMU Hz / std ms | IMU polling gaps >10 ms | Live Python peak RSS | Live CPU, one core = 100% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 360p | 4.37 ms | 10.89 / 11.32 / 11.86 ms | 200.00 / 0.538 | 0 | 228660 KiB | 50.58% |
| 540p | 8.41 ms | 17.41 / 21.36 / 22.37 ms | 199.99 / 0.546 | 0 | 234856 KiB | 69.86% |
| 720p | 13.77 ms | 29.93 / 37.11 / 72.71 ms | 199.93 / 0.566 | 2 | 246812 KiB | 110.72% |

Concurrent bypass at 720p observed 5992 IMU samples at approximately 200.00 Hz with no >10 ms gaps, and camera observation delay P95 37.70 ms. The live camera source clocks and host timestamp observations are comparable as recorded; relative physical timing calibration is deferred. The reported live transport timer begins at the camera callback and ends after processing/pipe submission. The separate 500 ms replay lookahead and camera timestamp-to-callback delay are outside that timer.

Observed live bitrates were about 1.00, 2.00 and 4.00 Mbps. The 720p high-texture synthetic encoder achieved about 5.98 Mbps paced and 9.02 Mbps in the unpaced GPU+encoder workload under the same 4 Mbps requested setting. The settings were held constant; the device bitrates are reported as measured output.

## Investigation and evidence

The initial quick 720p replay missed the steady gate at 29.06 FPS. Synchronous readback was about 13.3 ms median and serial decode/conversion consumed the remaining frame period. Bounded parallel decode removed that overlap from the critical path. The 30-second optimized 720p paced replay passed at 30.01 processed and 30.03 observed encoded FPS with unchanged geometry, output settings and 15-frame lookahead.

The `long` matrix script exited 1 because the 540p-stage independent IMU startup bias guard rejected a candidate stationary interval. The preserved raw samples show per-axis gyro standard deviations near 0.0209/0.0346/0.0193 rad/s around the rejected window, above the 0.015 rad/s threshold. The 540p concurrent and diagnostic runs passed independently. See the original command statuses and the individual retest record.

Raw evidence remains on the Pi under `project16-day2/run.F6YS3EhH/outputs/day2-long/`, with local sanitized JSON and matrices under `outputs/day2/pi-long/`. `outputs/day2/pi-540p-imu-rejected.csv` retains the rejected IMU observations. No camera media were copied to the host. The optional HDMI workload was SKIPPED by operator direction.

## Sustained 720p30 and follow-up

**PASS.** `hybrid --profile 720p run LIVE_DIAGNOSTIC_WARP outputs/sustained-120 --seconds 120` exited 0. The 720p profile was selected because the 30-second synthetic and live diagnostic gates both passed. It observed, submitted and strictly decoded 3600 frames with zero camera gaps and queue drops. Camera cadence was 30.00583 FPS, processed steady rate 30.01009 FPS and FFmpeg progress paced encoder estimate 29.95473 FPS. One processed completion interval reached 57.27 ms, with distinct frame IDs and a stable camera timestamp interval. No overflow followed. Output was H.264 in MP4 at 1280×720 and 4.00027 Mbps, 60019958 bytes. Total wall time including startup and drain was 123.289 s.

The IMU observed 23988 samples in the camera observation window at 199.98474 Hz, 0.51817 ms interval std and 9.60520 ms maximum, with zero >10 ms gaps and zero observable queue drops. The camera queue high-water was 1 and IMU queue 112 including startup. P95 camera timestamp-to-observation was 33.512 ms. Callback-to-submission P50/P95/P99 was 28.435/30.083/38.732 ms. Median GPU readback was 13.616 ms, I420 conversion 2.518 ms and pipe submission 2.472 ms. Encoder drain measured 114.073 ms. Peak Python RSS was 243340 KiB and peak child RSS 134072 KiB. User+system mean CPU was 112.67% of one core. Thermal monitoring collected 237 samples over the 30-second matrix and sustained run, 39.9–53.0 °C with all flags 0x0. The sustained start/end samples were 46.2/46.7 °C.

The 540p independent IMU retest with unchanged gates exited 0, resolving the single rejected startup. It recorded 1000 active samples at 199.96233 Hz with 0.62315 ms interval std. The original matrix exit 1 remains recorded. The 720p live Ctrl+C test exited 0 and reported SKIPPED for the interrupted workload with all 62 processed frames strictly decoded after flushing. The Pi report, encoder logs and thermal series were copied to `outputs/day2/pi-sustained/`. Follow-up logs are in `outputs/day2/pi-followup/`.
