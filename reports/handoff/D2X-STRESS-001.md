# D2X-STRESS-001 — Restart, failure and monitored endurance

## Short tests

The Pi passed all ten controlled restart cycles, alternating 360p, 540p and 720p. The deliberate startup interrupt emitted zero frames and cleaned up successfully. The live interrupt flushed and decoded 57 frames. All eight ordinary cycles strictly decoded 60/60 frames. Deliberate overload reached the queue limit and accounted for all 120 input frames: 57 drop-newest rows and 63 decoded frames. The short-cycle JSON is in `outputs/day2x/final-pi/d2x-cycles/reliability.json`.

Host tests exercise true subprocess reaping after partial setup, injected pipe backpressure and closure, I2C read errors, replay worker shutdown while its queue is full, duplicate IDs and sensor timestamps, malformed timestamps, storage setup failure and recovery. Native tests inject shader and framebuffer initialization faults and exercise context reuse, strided buffers and malformed parameters.

## First monitored trial and memory correction

The first 900-second 720p diagnostic ran through acquisition but failed the watchdog at second 911.8. During acquisition Python RSS was approximately 243436 KiB. In the summary phase it reached 510732 KiB while a child used 82336 KiB. The growth crossed the existing limit and teardown escalated after the grace period. Thermal and throttling safeguards stayed clear. The evidence remains in `outputs/day2x/final-pi/d2x-soak15/`. This trial was not accepted.

The root cause was retaining every parsed IMU CSV row through downstream decoding and summarization. The memory fix streams the CSV and retains only the active timing columns and drop count before running verification. A synthetic large-unused-column test confirms bounded allocation with the same interval and count results. The retry preserves the original profile, bitrate, thresholds, reserves and stop policy.

A separate laptop comparison ran the old and new summary against the same 119966 active observations from the captured 600-second CSV. All summary fields except elapsed processing time matched exactly. Peak process RSS fell from 314876 to 165540 KiB (−47.4%) and processing time from 0.602 to 0.374 s. This compares reporting memory and result equivalence on the host. The Pi watchdog is the end-to-end evidence. See `outputs/day2x/imu/memory-comparison/`.

## Second monitored trial and video verifier correction

The second run captured, processed, submitted and decoded all 27000 frames at 720p30. Camera and processing ran at 30.0058 and 30.0063 FPS. Aggregate encoder cadence was 30.0014 FPS. The observed camera queue high-water mark was one frame. There were zero camera sequence gaps or queue drops. The watchdog measured 297540–301276 KiB combined RSS during the warm capture and a 384224 KiB peak including verification, down from 593068 KiB in the first run. It observed a maximum 56.0 °C, no flags and at least 49.08 GiB free.

This trial still failed the watchdog deadline at 1262.28 s. FFmpeg's strict decode and FFprobe's separate `-count_frames` decode together exceeded the 360-second post-capture allowance. The subsequent pipeline report confirmed all checks had finished and the workload exited 0. This does not override the recorded watchdog FAIL. The analysis preserved the old reports and uses the same limit. The updated verifier reads stream metadata with FFprobe and counts the frames it strictly decodes through FFmpeg's final progress report, using passthrough to avoid frame synthesis. The host regression counts a seven-frame test clip and rejects a mismatched frame count or profile. [FFmpeg progress and passthrough documentation](https://ffmpeg.org/ffmpeg.html#toc-Advanced-options)

During the second capture the IMU supplied 179893 observations at 199.9264 Hz, with no nonmonotonic timestamps or software queue drops. It recorded 11 polling intervals above 10 ms, with a 128.24 ms maximum. These are observable polling gaps. They do not identify the number or timing of the sensor's unobserved hardware samples.

## Accepted monitored trial

The Pi release at `5b52e07886f97ec4caac061ebcfa3401dde5b75c` first passed the 720p marker check (0.317 px maximum centroid error), then strictly decoded 900/900 in the 30-second preflight. The 900-second run used the same watchdog limits and explicit libyuv at 1280×720, 30 FPS and 4 Mbps requested H.264. Watchdog and workload each returned exit 0. The last of 202 watchdog samples was at second 1007.12, compared with 903.80 seconds for the workload through capture and drain. The strict check completed during the next watchdog polling interval. The original two watchdog failures are kept as evidence.

| Measure | Accepted run |
| --- | ---: |
| Camera captured / processed / submitted / decoded | 27000 / 27000 / 27000 / 27000 |
| Camera / processing / estimated encoding cadence | 30.0057 / 30.0063 / 30.0031 FPS |
| Camera sequence gaps and application drops | 0 and 0 |
| Camera / IMU queue high-water marks | 1 / 242 |
| Callback-to-encoder pipe P95 / P99 | 29.23 / 35.90 ms |
| Synchronous GPU readback median | 13.72 ms |
| IMU rate and count | 199.8712 Hz, 179844 observations |
| IMU nonmonotonic timestamps / software queue drops | 0 / 0 |
| IMU poll gaps over 10 ms / maximum interval | 11 / 440.18 ms |
| Combined warm / final minute RSS medians | 297794 / 301386 KiB |
| Combined RSS peak including verification | 384388 KiB |
| CPU temperature and flags | 45.7–56.0 °C, all `0x0` |
| Minimum remaining storage | 48.42 GiB |
| Output actual bitrate / size | 3.99992 Mbps / 450104791 bytes |

The largest IMU interval occurred 720.10 seconds into the active camera window. The preceding burst took 1.80 ms, leaving 438.38 ms between its completion and the next data-ready observation. The second run's longest two gaps show the same pattern. The available counters isolate the wait from the recorded burst read. They leave scheduling, I2C status polling and data-ready behavior unresolved. The video stream retained every input frame. The IMU acquisition clock records polling events and cannot establish exact sample loss through these gaps.

The accepted report, thermal/RSS trace and FFmpeg progress are in `outputs/day2x/final-pi/outputs/d2x-revised-soak/`. The derived polling observations are in `outputs/day2x/final-pi/long-imu-polling-gaps.csv`. Full IMU CSVs remain under local ignored `outputs/day2x/pi-raw/`. Live video remains on the Pi. The optional 30-minute run was SKIPPED.
