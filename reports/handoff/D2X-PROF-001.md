# D2X-PROF-001 — Revised baseline and stage profiling

The preserved benchmark deployment was `daa69496e054c581aed22fd91ad74b085866f02b`. It used the same 900-frame inputs and 30 FPS profile settings in the original and repeated unpaced GPU+H.264 runs.

| Size | Original processed FPS | Reproduction 1 | Reproduction 2 |
| --- | ---: | ---: | ---: |
| 360p | 119.35 | 116.11 | 118.61 |
| 540p | 56.11 | 56.92 | 55.96 |
| 720p | 32.45 | 32.81 | 32.65 |

The 30-second 720p live reproduction achieved 30.023 processed FPS and callback-to-pipe P95 29.268 ms. Its median readback was 13.708 ms and median BGRA→I420 conversion 2.517 ms. These agree with the historical 120-second medians within ordinary run variation.

1. Synchronous readback and completion dominated the GPU path at about 13.8 ms on 720p.
2. Software decode takes about 11 ms in full replay but runs on a bounded worker, so the work overlaps the GPU path. Input BGR-to-BGRA conversion still entails a separate allocation and transfer.
3. BGRA-to-I420 conversion took about 2.51 ms in the original 720p unpaced path, with additional encoder pipe submissions subject to backpressure.

The audited path adds a camera visible-plane copy timer, Python/native call overhead residual, pose construction/startup times, ledger write total, decode, conversion and per-stage percentiles. Warp bridge residual includes Python marshalling, inverse matrix, native validation and CPU bookkeeping. It is not a pure ctypes cost. Native draw submit is CPU-side and can be short even with GPU work outstanding. OpenGL ES exposes the timer-query extension on this Pi. The normal path does not enable queries on every frame and makes no claim of isolated GPU execution time from readback wall time. Encoder progress samples are aggregate software observations, not exact hardware completion timestamps. Callback-to-pipe latency excludes hardware sensor exposure and encoder completion.

The raw camera copy, texture upload, CPU-visible readback, I420 conversion and pipe remain explicit. No DMA-BUF path was introduced. Baseline JSON is in `outputs/day2x/baseline/`; experimental and final data are in `outputs/day2x/experiment/` and `outputs/day2x/final-pi/`.
