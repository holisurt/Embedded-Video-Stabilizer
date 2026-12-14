# D2X-PROF-001 — Revised baseline and stage profiling

The preserved benchmark deployment was `daa69496e054c581aed22fd91ad74b085866f02b`. It used the same 900-frame inputs and 30 FPS profile settings in the original and repeated unpaced GPU+H.264 runs.

| Size | Original processed FPS | Reproduction 1 | Reproduction 2 |
| --- | ---: | ---: | ---: |
| 360p | 119.35 | 116.11 | 118.61 |
| 540p | 56.11 | 56.92 | 55.96 |
| 720p | 32.45 | 32.81 | 32.65 |

The 30-second 720p live reproduction achieved 30.023 processed FPS and callback-to-pipe P95 29.268 ms. Its median readback was 13.708 ms and median BGRA→I420 conversion 2.517 ms. These agree with the historical 120-second medians within ordinary run variation.

For a paired GPU-only follow-up, the original and optimized deployments each used the preserved 900-frame input and no encoder. All six commands exited 0. Processed FPS for Day 2 / Day 2+ was 177.94 / 175.68 at 360p, 84.48 / 85.65 at 540p and 47.91 / 50.13 at 720p. Compared with the serial matrix, 720p differences changed sign and the 360p decline shrank. This workload does not use libyuv and the measurements do not establish an isolated GPU regression. Output is in `outputs/day2x/baseline/gpu-only-control/`.

1. Synchronous readback and completion dominated the GPU path at about 13.8 ms on 720p.
2. Software decode takes about 11 ms in full replay but runs on a bounded worker, so the work overlaps the GPU path. Input BGR-to-BGRA conversion still entails a separate allocation and transfer.
3. BGRA-to-I420 conversion took about 2.51 ms in the original 720p unpaced path, with additional encoder pipe submissions subject to backpressure.

The audited path adds a camera visible-plane copy timer, Python/native call overhead residual, pose construction/startup times, ledger write total, decode, conversion and per-stage percentiles. Warp bridge residual includes Python marshalling, inverse matrix, native validation and CPU bookkeeping. It is not a pure ctypes cost. Native draw submit is CPU-side and can be short even with GPU work outstanding. The isolated Pi probe accepted 180/180 non-disjoint TIME_ELAPSED_EXT samples around a 720p identity draw. P50/P95/P99 were 6.522/6.539/6.550 ms. Client readback was outside the query. Driver tile-store semantics can affect what the draw interval includes. The normal path leaves queries disabled and its wall timings are reported separately. [Khronos extension semantics](https://registry.khronos.org/OpenGL/extensions/EXT/EXT_disjoint_timer_query.txt) Encoder progress samples are aggregate software observations, not exact hardware completion timestamps. Callback-to-pipe latency excludes hardware sensor exposure and encoder completion.

The raw camera copy, texture upload, CPU-visible readback, I420 conversion and pipe remain explicit. No DMA-BUF path was introduced. Baseline JSON is in `outputs/day2x/baseline/`; experimental and final data are in `outputs/day2x/experiment/` and `outputs/day2x/final-pi/`.
