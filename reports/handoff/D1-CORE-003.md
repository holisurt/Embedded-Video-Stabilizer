# D1-CORE-003 — Offline CPU reference

**PASS** — added recording/replay, synthetic generation, offline CLI, evaluation, `scripts/reproduce_day1.sh` and the end-to-end `test_offline.py` integration test. Updated ARCHITECTURE, DECISIONS and PROGRESS. Dataset schema follows existing frame/IMU/calibration naming and adds explicit CFR lineage.

| Workload | Decoded raw / stabilized | Max pose error | Jitter RMS change (°/s) | Same-crop marker residual (px) | CPU offline wall time / rate |
| --- | ---: | ---: | ---: | ---: | ---: |
| Stationary | 150 / 150 | 0° | 0 → 0 | 0.152 → 0.198 | 2.343 s / 64.02 frames/s |
| 5 Hz roll shake | 150 / 150 | 0.008251° | 42.296 → 20.493 (51.55% lower) | 7.547 → 3.731 (50.56% lower) | 2.514 s / 59.66 frames/s |
| Slow roll with shake | 150 / 150 | 0.008251° | 42.296 → 20.500 (51.53% lower) | 7.566 → 3.786 (49.96% lower) | 2.548 s / 58.86 frames/s |

All runs used seed 16, 1280×720 at 30 FPS, 995 samples at 200 Hz, 15 future frames, strength 0.5, zoom 1.15 and queue capacity 24. Peak pending count was 16, losses and rejections were zero, and invalid pixel fraction was zero for all frames. Zoom alone retains approximately 75.61% of the source area. Deliberate slope was 3.021 °/s against 3 °/s injected. The positive alignment was +7.25 ms and the deliberate scenario used −12.25 ms. Synthetic roll imagery is rendered using OpenCV affine projection with reflected texture extension at original source edges. The CPU stabilizer accounts for its own invalid pixels independently.

- `./scripts/smoke_test_host.sh` exit 0, 24 unit and 3 integration tests plus SystemC. The short integration test also rejects missing frame records and aborts an incomplete result after a decoded count mismatch.
- `/usr/bin/time -v -o outputs/day1-verified/timing.txt ./scripts/reproduce_day1.sh verified` exit 0. All three scenario gates passed. The full sequential run took 17.98 s, with 301892 KiB maximum RSS and 357% mean CPU measured as process user+system CPU time divided by wall time. Per-scenario rates time input loading, pose processing, decoding/warping, software encoding and lineage output. Generation and evaluation are outside those rates.
- `ffmpeg -nostdin -v error -xerror -i <clip> -f null -` exit 0 on all six videos. `ffprobe -count_frames` reported 150 decoded frames for each, MPEG-4 Part 2, 1280×720, 30/1. Host Ubuntu 26.04.1 x86_64, Python 3.14.4, NumPy 2.3.5, OpenCV 4.10.0, FFmpeg 8.0.1. Peak RSS and rates are host diagnostics.
- JSON gates, exact CSV frame/PTS lineage, comparison image and mask file were checked. Local evidence is in `data/day1-verified/` and `outputs/day1-verified/`. Metrics preserve the Git revision and dirty working-tree state observed during the run.

The measured replay entry requires a valid same-motion version 1 dataset with measured calibration and rectified input. Day 1 verification is synthetic. Real rig quality, embedded throughput and processed-frame hardware encoding remain open.
