# D2XX-CLOSE-001 — MPU6050 timing hardening

## Scope and legacy evidence

The starting tree was clean at `1047cefd9fc1e7d3cf2fc550a262f61da807c9e5`. The camera and MPU6050 were stationary, with separate mounts. The baseline video test was the accepted 900-second 720p diagnostic at `5b52e07`. It preserved 27000 video frames, observed 179844 IMU samples at 199.8712 Hz, and recorded 11 host observations separated by more than 10 ms. The 600-second independent IMU control recorded 119966 observations at 199.9425 Hz with zero such gaps.

The legacy audit aligns adjacent IMU ready times, original sensor rows, camera callback observations, per-frame GPU and encoder timings and aggregate FFmpeg progress using CLOCK_BOOTTIME. It accounts for all 11 events. Nine were 10.24–11.43 ms; the other two were 21.43 and 440.18 ms. The preceding burst at the largest gap took 1.80 ms, and the next readiness was observed 438.38 ms after the burst. During the gap there were 13 camera callbacks and 14 completed frames. The ±100 ms frame window around that interval peaked at 14.07 ms readback, 2.52 ms pipe submission and 4.25 ms camera copy. The other 900-second trial recorded gaps of 119.14 and 128.24 ms with ordinary preceding bursts and no video frame loss.

The original recording exposes completion markers and stage durations. It had no per-attempt status, wake, CSV call time, GIL acquisition, scheduler or GC trace, and did not store a BOOTTIME clock sample alongside the watchdog's wall-clock timestamp. The continued video processing rules out an application-wide stop for the entire 440 ms, but driver waiting, thread descheduling, runtime contention and sensor readiness remain possible in the affected thread. Callback coincidence alone does not identify a cause. The targeted journal query for I²C and MMC faults in the original run returned no entries and cannot exclude silent delays.

## Instrumentation and gap policy

The opt-in `EVS_IMU_TIMING=1` appends poll count and total/max wall time, the largest excess over the requested 0.5 ms wait, prior CSV call wall time, acquisition thread CPU and scheduler run-queue counters, and queue publication duration and BOOTTIME completion. Existing ready and burst timestamps are retained. Poll wall time includes Python, I2C, scheduling and GIL return effects. A wait overrun may include descheduling or GIL reacquisition. The per-thread schedstat counter can be unavailable or incomplete when the kernel runtime setting is disabled. A GC callback reports cyclic collections lasting at least 0.5 ms; ordinary allocation, reference-counting and GIL ownership are uninstrumented. Frame metadata includes the previous ledger write and camera copy durations. The existing watchdog safety limits are unchanged and now sample BOOTTIME, CPU, I/O pressure and VM counters at the original five-second cadence. [Linux schedstat semantics](https://docs.kernel.org/scheduler/sched-stats.html) · [Python 3.13 GC interface](https://docs.python.org/3.13/library/gc.html#gc.callbacks)

The Pi kernel does not expose `/proc/pressure/io`. The watchdog in the deployed endurance revision left the CPU and VM fields empty when this optional file was absent. Its BOOTTIME, thermal, disk and RSS fields remained available. A separate read-only BOOTTIME sampler captured CPU and VM fields every five seconds during the run. Future runs of the patched watchdog keep CPU and VM fields independently of PSI availability. These system samples can describe the observation window, while the per-thread timings provide the finer-grained evidence.

Live reports separate timing acceptance from video transport, count observed intervals at or above 10 ms and track ID discontinuities, dropped queue entries and nonmonotonic timestamps. Polling IDs count host observations. They cannot identify sensor updates never observed by the host. The startup bias rejects discontinuous reference windows. Measured replay caps the configured gyro interval strictly below 10 ms, rejects invalid sessions before producing output, and does not extrapolate. Synthetic fixtures retain their declared gap limit. The fault injection covers 10, 20, 50, 100 and 440 ms even under deliberately permissive measured metadata. A separate valid case exercises the measured contract before injecting gaps. The physical calibrated live mode remains blocked.

The isolated recorder candidate uses the same MPU6050 settings and worker, stamps and converts the same records, and owns its CSV stream. It transmits bias, errors and final counters through a control pipe. The bounded raw observation queue is local to that process. No boot, GPIO, I2C clock, realtime policy or priority changes were made.

## Short experiment findings

All 14 matrix commands exited 0 at `5c9a6bd`. Video diagnostics passed separately from the timing target. The instrumented thread and dedicated process respectively saw peak intervals of 8.91/7.52 ms in the first full 720p trial and 7.84/13.87 ms in the 60-second reverse-order trial. At full 540p the peaks were 7.41/7.72 ms. During the 60-second process outlier, the thread run-delay counter advanced 9.48 ms over the observed sample-publication interval, and requested waits and I2C status calls took longer. The previous burst took 1.90 ms and the preceding CSV call took 0.11 ms. This episode occurred outside the camera interpreter. The Pi's `kernel.sched_schedstats` read 0, so positive per-thread delay observations are useful and zero alone does not exclude scheduling wait. The data do not establish a consistent process advantage or support moving acquisition into C++.

The standalone thread's 20.72 ms interval followed a 19.42 ms burst-call wall time. The GPU-only 720p thread's 14.72 ms interval included an 11.67 ms observation CSV call after the preceding queue publication. Its preceding burst took 2.31 ms, the next status poll took 0.68 ms, and the trace had no measured wait overrun. CSV-call wall time includes filesystem buffering, interpreter work and scheduling. Moving that call off the acquisition lane addresses a measured path even though the 440.18 ms legacy episode cannot be classified retrospectively. The candidate sends 16-row batches to a writer with a 64-batch limit. On saturation or disk errors it fails the capture explicitly. Final partial batches drain on normal shutdown.

| Inline thread workload, 25 s | 540p P95 / P99 / maximum interval, ms | 720p P95 / P99 / maximum interval, ms |
| --- | ---: | ---: |
| IMU alone | Same sensor configuration | 6.319 / 6.352 / 20.720 |
| Camera + IMU | 5.999 / 6.313 / 6.768 | 5.984 / 6.284 / 6.822 |
| Camera + IMU + GPU | 5.997 / 6.281 / 7.037 | 5.788 / 6.193 / 14.716 |
| Camera + IMU + GPU + H.264, tmpfs | 6.034 / 6.364 / 7.344 | 5.890 / 6.452 / 9.953 |
| Full recording, SD-backed | 5.989 / 6.349 / 7.409 | 5.893 / 6.378 / 8.909 |

At `e7443c9`, all six 30-second recorder trials decoded 900/900 and passed video acceptance. Two instrumented inline trials had three intervals over 10 ms combined, with 10.58 and 10.73 ms maxima. Two batched thread trials had one such interval combined, with 7.95 and 11.37 ms maxima. The acquisition-lane recorder call median dropped from 77.5–81.2 µs to 35.9–36.6 µs. The observed call maxima dropped from 3.55–4.05 ms to 0.48–0.50 ms. P99 IMU intervals in the two batched runs were 6.36 and 6.27 ms, versus 6.26 and 6.34 ms inline. The shorter acquisition-lane call is verified; the counts in these short runs do not establish a reliable long-tail reduction. The 11.37 ms batched event included 5.79 ms wait overrun and 5.54 ms run-queue wait with a 0.042 ms preceding enqueue. The one process-plus-batch run had a 9.67 ms maximum and no gaps. With tracing disabled, the batched thread control still recorded one 10.29 ms gap with a comparable 199.964 Hz rate. Hardware identity, original pixel/marker gates and synthetic stabilization passed.

The selected runtime preserves the thread, defaults to batched recording and retains inline logging for diagnostic A/B. The process candidate is preserved by its experiment revisions so the production path has no extra process or IPC. The current tests explicitly block the batched disk writer and fill its small test queue, confirming immediate error reporting and ordered flush after it resumes.

The batched trace runs measured approximately 108.46–108.47% of one CPU core including the encoder child, versus 109.55% for the single trace-off control. The timing percentile distributions were comparable across these short trials. This comparison found no observable instrumentation penalty at the resolution of the experiment. It does not bound instrumentation effects on rare scheduling outliers.

## Selection and acceptance gates

Normal operation targets near 200 Hz and complete accounting of software-observed samples. The long test targets zero intervals above 10 ms, 720p30 operation with zero unexplained video drops, strict full decode, no thermal throttling and bounded memory/disk. Video acceptance and IMU continuity are reported separately. An acquisition change is retained if the same workload shows a meaningful, reproducible improvement in timing without degrading video or device shutdown. The five stage conditions differ by the active hardware and by disk versus RAM-backed output. The RAM-backed condition still performs encoding and metadata operations, while tmpfs replaces the SD-card write path. Only metadata is retained from its temporary capture.

## Acceptance results

The retained source was `157afbff808b2129cdd7c9198980e21cbaac1520`, deployed to `/home/pi/project16-day2/run.Ymf5Hb2z`. The preliminary 30-second run passed video and IMU timing: 900/900 decoded, 199.964 Hz and a 9.854 ms maximum. The 900-second video/watchdog acceptance passed (exit 0). The IMU continuity target failed. This is a partial acceptance for the iteration.

| 900-second 720p diagnostic | Day 2+ original | Day 2++ batched thread |
| --- | ---: | ---: |
| Video captured / strictly decoded | 27000 / 27000 | 27000 / 27000 |
| Capture / processing / encoder observation cadence, FPS | 30.0057 / 30.0063 / 30.0031 | 30.0058 / 30.0064 / 30.0034 |
| Callback-to-submission P95, ms | 29.23 | 29.46 |
| IMU active observations / effective Hz | 179844 / 199.8712 | 179934 / 199.9728 |
| IMU median / P95 / P99, ms | 5.097 / 5.875 / 6.489 | 5.116 / 5.887 / 6.365 |
| IMU interval std / maximum, ms | 1.167 / 440.184 | 0.587 / 18.634 |
| IMU intervals over 10 ms | 11 | 12 |
| Camera sequence gaps / software drops | 0 / 0 | 0 / 0 |
| Minimum free storage, GiB | 48.42 | 47.70 |
| Maximum temperature / flags | 56.0 °C / `0x0` | 54.5 °C / `0x0` |

Combined process RSS peaked at 385588 KiB during final decode. All 27000 source IDs and sensor timestamps matched output indices and CFR PTS. The 180685 recorded IMU rows including warm-up agreed with the software capture counters, with zero missing IDs, queue drops or nonmonotonic timestamps. Exact physical sample loss remains unobservable using the current polled register path. The maximum interval improved in the observed pair of trials. The number of intervals above 10 ms increased and the original 440 ms mechanism remains unresolved.

The 12 retained-run gap events include eight with at least 4 ms of measured run-queue delay between sample publications. Two followed preceding burst calls of 7.87 and 9.45 ms. The largest interval included a 14.68 ms status-poll wall time after a 2.11 ms preceding burst, with a 0.08 ms preceding batched recorder call. The instrumentation measures the wall span of the status-read call and its return to Python. It cannot partition driver wait and wake-up or interpreter return delays inside that call. Every gap had a preceding enqueue below 0.17 ms and none overlapped a logged cyclic GC event. Host CPU/VM samples bracketed nine gaps, with about 29–32% aggregate CPU utilization across four cores, zero sampled writeback pages and no major fault increments in those windows. These are five-second context counters. They cannot resolve per-thread lock waits or brief I/O bursts. All 12 rows and nearby pipeline/IMU samples are in `outputs/day2xx/analysis/sustained-events/`.

At the retained Pi source, the Python 3.13 regression passed 42 unit and 10 integration tests, plus the native CTest contract. CPU/GPU equivalence passed 16/16 cases across 540p and 720p, the hardware encoder marker passed and 150/150 synthetic 720p frames passed the quality gate with 51.55% angular jitter reduction, 50.08% same-crop marker improvement and a maximum orientation error of 0.00826°. The host regression with the additional missing-PSI watchdog test passed 43 unit and 10 integration tests plus the SystemC smoke. The fallback CPU/VM reader was independently verified on the Pi after the soak. The soak used the recorded `157afbf` source and the original safety limits.

The sanitized `outputs/day2xx/day2xx_imu_timing_evidence.tar.gz` includes the original gap windows and pipeline evidence, short matrix and A/B runs, retained endurance trace, checks and a per-file SHA-256 manifest. The unmodified original raw IMU logs stay in the prior local ignored directories. The final acquired IMU CSV is included. Camera frames and video were excluded.

## Reproduction

```bash
./scripts/deploy_pi_day2.sh pi@raspberrypi.local --local-sdk
# In the printed Pi deployment directory:
./archive/imu-timing/benchmark_pi_imu_timing.sh outputs/d2xx-matrix-fresh 25
export PYTHONPATH=src EVS_IMU_TIMING=1 EVS_I420_BACKEND=libyuv
python3 archive/pre-rig-performance/reliability_pi_day2x.py sustain outputs/d2xx-sustain-fresh --seconds 900
python3 archive/imu-timing/audit_imu_gaps.py outputs/d2xx-sustain-fresh/live720 outputs/d2xx-gap-audit \
    --watchdog outputs/d2xx-sustain-fresh/watchdog.csv
python3 archive/imu-timing/summarize_pi_imu_timing.py outputs/d2xx-matrix-fresh outputs/d2xx-distributions
```

The calibrated live guard remains in force. HDMI is SKIPPED. Mounting, real motion-based timing, measured extrinsics and physical stabilization are BLOCKED.

Run `./scripts/benchmark_pi_imu_timing.sh outputs/d2xx-matrix-fresh 25` from revision `5c9a6bd` to reproduce the isolated-process comparison. At the retained revision it compares inline and batched CSV recording. `EVS_IMU_CSV=inline` selects the baseline recorder for a single live command. The measured fault cases, including no partial stabilization output, are in `tests/integration/test_offline.py`.
