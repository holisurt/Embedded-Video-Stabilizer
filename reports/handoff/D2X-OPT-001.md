# D2X-OPT-001 — Bounded readback and conversion experiments

## Round 1, PBO readback

Hypothesis: a driver-owned mapped pixel buffer could reduce the roughly 13.8 ms synchronous 720p readback cost. The candidate used the same shader, texture, readback format and encoding configuration, plus an explicit mapped PBO and bounded buffer. It passed native and 720p equivalence tests. Under release A/B on the same 150-frame input, median readback regressed from about 13.81 to 19.31 ms. Unpaced GPU+H.264 regressed from median 33.14 to 28.36 FPS. A separate one/two-slot fenced FIFO probe verified all 720p frame markers arrived in order. The two-slot median improved only from 48.76 to 49.11 FPS in that microbenchmark and adds a frame of occupancy. The release path keeps direct client readback. The opt-in PBO build remains as reproducible experiment evidence and is excluded from the production build.

## Round 2, libyuv I420 conversion

Hypothesis: the Pi's installed libyuv SIMD path reduces BGRA-to-I420 cost and leaves the H.264 driver/input layout unchanged. The candidate was explicitly selected using `EVS_I420_BACKEND=libyuv`. Plane layout, frame count and H.264 rate settings were identical. The chroma filters do not guarantee bit-identical samples. Correctness used known primary-color I420 values, decoded marker location, same-crop synthetic evaluation and strict H.264 decoding.

| 720p release A/B, same synthetic input | OpenCV I420 | libyuv I420 |
| --- | ---: | ---: |
| Median unpaced throughput | 33.14 FPS | 34.09 FPS |
| Median conversion | 2.514 ms | 1.757 ms |
| 8-second live transport P95 median across two trials | 32.26 ms | 30.94 ms |
| 8-second live conversion median across two trials | 2.521 ms | 2.115 ms |

Unpaced throughput improved 0.95 FPS (+2.9%) and conversion time decreased 0.76 ms (−30.1%). The encoded marker error was 0.317 px and complete short synthetic quality passed. All four live trials kept 240 frames. The two short live P95 pairs varied, so their 1.32 ms median improvement is descriptive. libyuv is retained as an explicitly selected, validated option. Without explicit selection, OpenCV remains the compatibility default. The optional library is loaded only when selected and never changes the hardware encoder verification.

Both variants requested 4 Mbps. The actual unpaced synthetic H.264 bitrate was 8.002 Mbps with OpenCV and 7.397 Mbps with libyuv, while the short live runs ranged from 3.996 to 4.005 Mbps. The measured converter cost isolates the conversion benefit. The small throughput difference also includes encoder behavior with the resulting image data.

An additional check decoded both five-second outputs, matched all 150 PTS, and compared the common valid pixel area to the decoded source translated by the known integer shift (+23, +11). Pooled BGR PSNR was 35.876 dB for OpenCV and 35.925 dB for libyuv. Grayscale PSNR was 36.301 and 36.170 dB respectively. These are fixture-specific channel fidelity measurements. The two conversions can produce different decoded samples. Evidence is in `outputs/day2x/experiment/common-mask-psnr.json`.

The practical requirement remains 720p30. Neither <10 ms direct readback nor the 36 FPS unpaced stretch target was established in these trials. Readback remains the largest cost. A future one-change experiment could measure driver-native BGR4 input versus I420, including V4L2 negotiation, chroma and pipe bandwidth, or compare removal of the camera BGRX copy with explicit buffer lifetime. No third optimization round was run here.

Reproduce using `archive/pre-rig-performance/experiment_pi_day2x.sh <matching-720p-dataset> <fresh-output>`. The source was `3c7d1c0435078d4e68689f32586fc0e78196620f` and both candidate libraries were rebuilt in Release. Each report records codec identity, conversion choice and graphics path. Paired and ring evidence is in `outputs/day2x/experiment/`.
