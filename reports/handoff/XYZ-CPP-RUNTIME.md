# XYZ-CPP-RUNTIME handoff

## Scope and recommendation

Use the C++ end-to-end runtime as a parallel demo on the tested Pi 4 and laptop. Keep the released hybrid demo available for rollback and as the numerical and performance reference. Native replay and live capture share the V2 geometry and bounded pose stream. Fifteen lookahead frames continue to account for about 500 ms at camera rate. The native port improves processing and resource use. The measured improvement is at the encoder input boundary.

Build, replay, receive, send and rollback commands are in the [runtime guide](../../docs/XYZ_CPP_RUNTIME.md). The branch is `dev/xyz-cpp-runtime`, based on `2c51e793d644fbba5d7e09fd23842d2cc245a4cb`. The tracked source includes the C++ runtime and CTest contract, exact launcher-derived profile, local SDK helper and Python-only validation harness. User artifacts and tests live outside Git under `/home/duyenhung/Project16-xyz-cpp`.

## Provenance and numerical verification

| Input | SHA-256 |
| --- | --- |
| GitHub release asset `Project16-V2-XYZ-Release.zip`, asset ID 907874149 | `d7f22be0f48b15c1f1f68e61b20f7ab9419eafcc1feaaaef4c5af4d3d7379d30` |
| ZIP member `project16_v2_live.py` | `2b8048aff8b5524c183a48d4fcb9c48c799aed7a18e61fb93766ae0d54e3858f` |
| C01 validation manifest | `08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f` |
| V2 retry A manifest, named by launcher | `29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad` |
| V2 first A manifest, supplemental | `ef68255503235716b803bd389aa74220c8c09afee7f224dee112aaf1de868d50` |
| Released 420-frame receiver TS | `8d14422578af8fccff1ff6e1a8f9a3dd7807c286fadf84ab45193afe795242de` |

The GitHub API tag and asset digest matched the local ZIP. ZIP CRC and all four member checksums passed. The launcher parser checked the original R_CI literals, signed offset +18 ms and 1.24× crop against `configs/xyz-demo.json`. The 960×540, 30 FPS and ±15 settings were checked against the tracked startup code. The runtime verifies the pinned C01 manifest and its five payloads using OpenSSL. The Pi sender uses a fresh bias from the established one-second warmup and 200-sample qualified stationary window. Replay uses each seal's original bias. [V2 release](https://github.com/holisurt/Embedded-Video-Stabilizer/releases/tag/v2-xyz-demo)

| Comparison at the same profile | Exact lineage and decisions | Maximum sign-aligned quaternion L2 | Maximum forward matrix entry difference | Pre-encode BGR and mask |
| --- | ---: | ---: | ---: | --- |
| Synthetic, CPU | 180/180, 176 kept | 3.91e−15 | 2.52e−12 | Exact, zero changed components or mask pixels |
| V2 retry A, CPU | 840/840 kept | 3.89e−15 | 5.12e−13 | Exact, zero changed components or mask pixels |
| V2 first A, CPU | 840/840 kept | 8.57e−15 | 6.11e−13 | SKIPPED. Supplemental geometry/lineage comparison |
| Pi V3D matched replay, V2 retry A | 840/840 kept in both pacing modes | 4.04e−15 | 4.97e−13 | Host CPU evidence covers full image/mask parity |

Lineage includes source frame ID, sensor and callback nanoseconds, latest contributing frame time, invalid classification and output index. Quaternion acceptance uses `min(norm(q₁−q₂), norm(q₁+q₂)) ≤ 1e−11`. Matrix tolerance is 1e−8 per entry. On the 8-bit pre-encode comparison, acceptance is at most 1e−6 mask XOR over the raster, 0.001 BGR MAE over the raster and 16 levels maximum on common valid pixels. OpenCV's 1/32-pixel interpolation table can make a subpixel rounding difference visible at a sharp edge. Actual CPU outputs were exact. Floating-point accumulation order explains the observed double-precision pose and matrix differences. The multi-angle synthetic case exercises valid-region boundaries. The known-axis native contract checks the world-to-camera sign and left multiplication, and the fixture asserts early/late missing support, a gap, invalid IMU samples and the final 15 retained tail frames.

The exported `final-replay/stabilized.mp4` is the new RAW/STABILIZED render. FFprobe counted 840 frames at 1920×540/30 FPS and strict FFmpeg decoding recovered both panel source IDs for every frame. The released 1920×582 MP4 has its own layout and encode provenance. The new clip uses `libx264` on the laptop and obtains geometry parity before composition or encoding.

## Matched timing

All arms processed and decoded 840/840 frames, with zero drops, unsupported poses or IMU gaps ≥10 ms in the dispatched stream. The steady summaries use 825 frames with a full lookahead window and 824 adjacent pipe intervals per arm. Values are milliseconds as median / P95 / P99.

| Scenario | Hybrid outside lookahead | C++ outside lookahead | Hybrid / C++ wall duration (s) | Hybrid / C++ runtime peak RSS (MiB) | Hybrid / C++ pipeline CPU time (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Laptop paced, OpenCV + libx264 | 8.07 / 11.01 / 13.17 | 7.37 / 9.18 / 9.82 | 28.32 / 28.30 | 282.0 / 63.1 | 23.27 / 21.20 |
| Pi paced, V3D + V4L2 H.264 | 37.45 / 78.35 / 96.57 | 25.15 / 44.72 / 83.64 | 28.49 / 28.49 | 319.9 / 145.6 | 65.02 / 47.11 |
| Laptop unpaced, OpenCV + libx264 | 244.65 / 276.74 / 330.52 | 177.37 / 212.82 / 216.25 | 6.33 / 4.53 | 412.3 / 130.1 | 22.87 / 20.07 |
| Pi unpaced, V3D + V4L2 H.264 | 332.32 / 542.17 / 555.44 | 776.14 / 847.41 / 873.15 | 24.72 / 19.78 | 387.1 / 203.6 | 70.76 / 59.23 |

Paced Pi replay reduced the median outside-lookahead interval by 12.30 ms (33%) and P95 by 33.63 ms (43%). The measured wall-clock lookahead remained about 500 ms. Both arms reached the requested cadence over the full workload. Steady observed pipe cadence averaged 30.798 and 30.194 FPS respectively, with burstiness reflected in the interval percentiles below. The first benchmark pass, using a broader pose timing scope, had Pi medians of 38.04 and 24.93 ms outside lookahead. The paced laptop benefit was 0.70 ms at the median.

Unpaced Pi replay finished 4.94 s sooner in C++ and filled the downstream FIFO more often. Median render queue wait rose from 278.95 to 740.36 ms. This increased the per-frame outside-lookahead latency despite greater offline throughput. The laptop unpaced run was also limited by the bounded queue, with a shorter queue delay in the C++ arm. The unpaced figures describe offline replay only.

| Pi paced stage | Hybrid median / P95 / P99 (ms) | C++ median / P95 / P99 (ms) |
| --- | ---: | ---: |
| Lookahead hold | 499.482 / 503.018 / 506.072 | 499.876 / 502.271 / 505.924 |
| Render queue | 2.019 / 24.539 / 40.479 | 0.068 / 0.109 / 48.029 |
| Frame pose and geometry | 1.649 / 2.288 / 2.603 | 0.010 / 0.015 / 0.024 |
| Rectification | 14.618 / 21.532 / 24.879 | 10.800 / 15.120 / 19.290 |
| Warp with mask and readback | 11.952 / 31.604 / 40.757 | 11.293 / 25.149 / 28.547 |
| GPU upload submission | 1.185 / 4.543 / 5.992 | 1.156 / 1.454 / 2.182 |
| GPU draw submission | 0.111 / 0.310 / 0.565 | 0.110 / 0.140 / 0.176 |
| GPU readback within warp | 7.626 / 12.456 / 14.626 | 7.509 / 9.864 / 13.160 |
| Panel copy | 1.494 / 1.992 / 5.291 | 0.990 / 1.537 / 2.217 |
| I420 conversion | 1.820 / 3.723 / 6.923 | 0.897 / 1.668 / 2.392 |
| Encoder pipe write | 1.838 / 5.970 / 8.124 | 1.084 / 1.843 / 3.817 |
| Steady submission interval | 31.322 / 44.225 / 55.167 | 33.188 / 38.315 / 48.985 |

The original stationary C++ live trial had 885 full-window timing samples. Its outside-lookahead median/P95/P99 was 24.40 / 25.62 / 37.42 ms, sensor-to-pipe latency was 560.67 / 562.65 / 576.75 ms, and the mean steady submission rate was 30.016 FPS. The camera ran at 30.006 FPS. Active IMU rate was 200.02 Hz, with 9.282 ms maximum spacing and 0.00520 rad/s bias-corrected RMS. The receiver captured the original MPEG-TS bytes. The repeat with the installed package also decoded 900/900 and measured 24.40 / 24.90 / 37.16 ms outside lookahead and 560.70 / 561.97 / 577.53 ms from sensor to pipe. No cross-clock latency was inferred.

### Measurement details

Both replay arms use the same sealed V2 retry A input, 960×540, 30 FPS, 1.24× crop, one stabilized panel, ±15 lookahead, two OpenCV threads, the same source decoder and FFmpeg options, and a bounded 33-decision render FIFO. The Python validation driver calls the released `experimental_xyz.make_stream`, `PoseStream`, rectifier and native GLES ABI. It schedules the same recorded camera and IMU availability events as the C++ replay. This makes the measurement a comparison of recorded work across languages on matched backends. The live camera stack is measured separately.

Stage values use per-frame monotonic observations. `outside_lookahead` is evaluated as completed encoder pipe write minus actual admission of the last contributing camera frame, for each frame before calculating percentiles. Receipt, encode, and display latencies are separate. Pose timing covers frame-time association and smoothing/warp geometry. The run metrics separately sum IMU dispatch wall time, which can include a synchronous frame decision. Rectification runs ahead of smoothing, so its cost overlaps the lookahead for most frames. The stage values cannot be added as independent latency budgets.

The C++ port keeps one rectified image per queued replay frame. The hybrid replay driver retains the original decoded plane and rectified image in its baseline frame object. This accounts for part of the memory difference. One direct C++ consumer reads the native IMU FIFO during live capture, while the released hybrid uses a Python relay. The replay comparisons exclude that live-acquisition difference. GPU shaders, synchronous readback and encoder configuration are shared. The lower pose timings reflect native quaternion/geometry math. The observed queue, memory and warp changes include buffer ownership, interpreter/library-boundary costs and scheduling. There is no separate zero-copy or encoder optimization in these results.

## Acceptance and operational evidence

| Status | Check | Evidence |
| --- | --- | --- |
| PASS | Native build and runtime on both machines | Release CMake build, install and 5/5 CTests on x86-64 and ARM64; runtime commands used a PATH with FFmpeg/FFprobe and no Python. |
| PASS | Hybrid regression | 100 unit tests, 54 integration cases with two skips, and five-frame SystemC simulation returned 0. |
| PASS | Negative runtime cases | An input with five video frames and 180 ledger rows exits 1. A modified C01 payload is rejected before output creation. |
| PASS | Sealed receiver loopback | Replayed the original 5,702 paced datagrams. Input, native receiver, and forwarded native receiver TS were byte-identical. All 420 decoded IDs agreed with the sealed sender. |
| PASS | Pi stationary live | Two 30-second concurrent native IMX219 and MPU6050 trials, including the installed package. Each trial had 900/900 camera decisions, hardware submissions, encoded and decoded frames. Sender and receiver TS matched byte-for-byte and all source IDs matched the native ledger. Camera sequence loss, queue drop, invalid poses and ≥10 ms active gyro gaps were all zero in this run. Six libcamera startup buffers were explicitly discarded before source frame zero. V3D 4.2.14.0 and bcm2835-codec `/dev/video11` were observed. Throttle flags stayed `0x0`. |
| FAIL, resolved | Initial Pi startup smoke | The initial native sender rejected libcamera `FrameStartup`. The port now requeues startup buffers until the first successful frame and records their count separately. The successful 30-second trial supersedes the first attempt. |
| FAIL, historical | C02 calibration | The V2 demo profile is experimental. No new calibration was performed. |
| UNVERIFIED | Optical live motion and physical display timing | No operator moved the rig. Motion parity comes from saved capture A and the synthetic fixture. Run the FFplay command for interactive viewing. Physical screen latency still requires synchronized instrumentation. |

## Evidence locations

- Laptop root `/home/duyenhung/Project16-xyz-cpp`. `capture-v2-retry/`, `capture-v2-first/`, `c01/`, `released-sender/` and `released-receiver/` retain the original seals. `final-replay/`, `synthetic-cpp-final/`, `control-host-*/`, `control-pi-*/`, `pi-live-sender/` and `pi-live-receiver/` contain raw CSV/JSON logs or decoded output.
- Pi root `/home/pi/project16-xyz-cpp`. The native build is under `build/`, installed runtime under `dist/`, and all new sender results under that root. The Pi's original V2 sender bundle was verified and compared with the saved laptop TS. Its 185 non-cache files matched their pre-task hashes. Original worktree status, modified bytes, untracked files, index, main, local tags, remote refs and both release asset metadata matched their pre-task snapshots.
- CMake install uses a relative `$ORIGIN/../lib` runtime path. The versioned OpenCV, json-c, OpenSSL, Mesa EGL/GLES, libcamera and libyuv dependencies come from the target distro. FFmpeg and FFprobe are separate executables. The local Pi SDK uses OpenSSL 3.5.10 headers with the installed OpenSSL 3.5.7 library and the stable EVP SHA-256 API. No system packages were installed or upgraded.
