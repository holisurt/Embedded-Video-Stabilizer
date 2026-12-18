# Experimental live XYZ on Pi 4 Ethernet

December 18, 2026 (ICT). [Operator commands](../../docs/EXPERIMENTAL_XYZ.md) · [Laptop evidence](../../outputs/experimental-xyz-20261218T111229Z/)

## Course closeout

The subsequent operator motion run used the same deployment and the direct STABILIZED layout. The recovered Pi tap matches the laptop TS exactly. The camera captured 420 frames. The sender submitted 416 and the laptop decoded all 416. The four omitted source IDs 196, 210, 347 and 372 have an `imu_discontinuity` decision. The TS and offline comparison are packaged for submission, with a stream-copy MP4 for direct playback. The 30.11 fps and 578 ms P95 measurements below belong to the earlier `direct-bounded` trial. [Submission assets and exact source provenance](../evidence/project16-demo/README.md) · [Course results](../PROJECT16_RESULTS.vi.md)

The staged branch exported to a clean directory passed the profile/C01 check, host smoke (100 unit cases with one skip, 54 integration cases with four skips, and SystemC) and the opt-in legacy 600-frame UDP loopback. The course ZIP passed extraction, all ten manifest checks and strict decode of both presentation clips and the original receiver TS. Closeout used the existing physical run and its sealed logs.

## Inputs and launch

- The operator approved the previous real-camera offline preview and provided the experimental profile. Its SHA-256 is `33b0e8add49e23b471b8ed139e2da2896bc57570e9a23c2b31fe21c14c454c0e`. The profile supplies R_CI, strength 1.0, crop 1.12×, lookahead 15 and +23 ms under `t_camera = t_imu + offset`.
- The sender checks the C01 validation manifest and each camera frame's signature before pose association. The accepted signature is 960×540 XRGB8888, 3840-byte stride, zero rotation, 1920×1080 10-bit IMX219 sensor mode and ScalerCrop (688, 700, 1920, 1080). The sealed C01 manifest digest is `08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f`. Camera exposure in the full optimized run was 8998 µs.
- Each trial takes a new 200-sample stationary gyro bias after warmup. Continuous pose uses native MPU6050 observations and camera sensor timestamps on Pi CLOCK_BOOTTIME. At an IMU discontinuity, supported poses drain with clipped windows and unsupported frames get an invalid decision. The sender omits unsupported frames from the STABILIZED stream.
- The laptop receiver bound to Ethernet before the Pi sender was started. The Pi route used `eth0` from 10.42.0.2 to 10.42.0.1, with the laptop route over `eno1`. The receiver forwarded the live TS to an FFplay window labeled EXPERIMENTAL XYZ.
- The native build passed 4/4 CTests on Pi 4 Model B Rev 1.5. Later archives reused the same verified native binaries. GPU SHA-256 is `3fa6214dc1393805bf5e3a528b374bbe7fce6d685c4ad30a487a306e255a8ca2`. IMU SHA-256 is `8e0e7e33dc22b1d49d6a547ce1fdf3a7de2ca971c93e86a2b0b1a25c8d459c8c`. Host smoke covered 100 unit and 60 integration cases, with 1 and 5 skips respectively, plus the SystemC baseline. The final targeted XYZ and roll suites passed 11/11.
- The final deployed archive is revision `8877ce6e43586992b56f0f055351e65ee951182b` at `/home/pi/project16-day3/experimental-xyz.pNSrKVqQ`. The archive and C01 seals were verified on Pi before the camera trials. Earlier deploy revisions and outcomes are recorded alongside the evidence.

## Observed iterations

| Mode and log prefix | Captured | Sent / decoded | Pi pipe / laptop decode fps | Result |
| --- | ---: | ---: | ---: | --- |
| Original paired, `paired` | 49 | 22 / 0 | — | GPU FIFO full at 18. Laptop receiver's startup deadline expired before the first datagram. |
| Original direct, `direct` | 53 | 26 / 26 | — | GPU FIFO full at 18. |
| Rectification before smoothing, paired, `paired-optimized` | 420 | 417 / 417 | 29.11 / 28.37 | Three unsupported poses. |
| Rectification before smoothing, direct, `direct-optimized` | 420 | 420 / 420 | 30.31 / 29.30 | One IMU interval of 10.140 ms. All source IDs decoded in order. |
| Packed validity mask and earlier tail drain, paired, `paired-final` | 420 | 417 / 417 | 28.52 / 28.66 | Unsupported IDs 49, 72, 246. |
| Two OpenCV threads, paired, `paired-threaded` | 48 | 37 / 37 | — | GPU FIFO full at 18 after an IMU discontinuity. |
| Two OpenCV threads, direct, `direct-threaded` | 420 | 415 / 415 | 29.59 / 29.74 | Five unsupported poses. |
| Extra window capacity, paired, `paired-bounded` | 420 | 414 / 414 | 29.40 / 29.55 | Six unsupported poses. |
| Extra window capacity, direct, `direct-bounded` | 420 | 420 / 420 | 29.98 / 30.11 | All source IDs decoded in order. Two IMU intervals at or above 10 ms. |

The original pair and direct runs took approximately 57.1 and 56.5 ms respectively at the GPU call boundary, including rectification and the CPU support mask. Moving rectification before smoothing and using the fully supported interior shortcut lowered those calls in the matched next pair/direct deployments to 16.4 and 10.5 ms median. Paired composition and I420 conversion took 4.47 and 2.69 ms median, compared with 1.66 and 1.33 ms for direct. The direct run brought sensor-to-pipe median/P95 from 794/894 to 578/589 ms in that comparison. Both runs used the full clipped lookahead policy.

The Pi rectification microbenchmark used 35 samples per setting after five warmup calls on a fixed generated input. Median was about 17.9 ms for one OpenCV thread and 10.2 ms for two, with bitwise identical output. This benchmark guided the thread count. Live transport evidence comes from the physical camera and IMU trials.

The sender-to-receiver audit verifies both bundle seals, exact MPEG-TS bytes, strict saved-stream decoding, encoded PTS sequence and source IDs read from the decoded panels. Direct mode decodes one image per valid source frame. Paired mode decodes a RAW and STABILIZED image carrying the same source ID within a single 1920×540 frame. Source ID gaps are distinct from encoded frame PTS gaps.

## Final real-camera comparison

| Measurement | Paired | Direct |
| --- | ---: | ---: |
| Sensor cadence | 30.006 fps | 30.006 fps |
| Camera queue peak / capacity | 1 / 24 | 1 / 24 |
| IMU queue peak / capacity | 113 / 1024 | 75 / 1024 |
| Native IMU FIFO peak | 22 | 21 |
| GPU queue peak / capacity | 23 / 33 | 16 / 33 |
| IMU intervals ≥10 ms and maximum interval | 10 at up to 13.150 ms | 2 at up to 10.550 ms |
| Sensor-to-pipe median / P95 | 816.9 / 851.9 ms | 573.5 / 577.8 ms |
| Local first UDP datagram to first decode | 264.4 ms | 232.9 ms |
| Composition and I420 conversion medians | 5.69 and 3.03 ms | 1.91 and 1.70 ms |
| Maximum GPU queue wait | 744.8 ms | 360.2 ms |

Neither trial recorded camera sequence loss, IMU queue loss, native IMU FIFO overflow, GPU queue overflow or missing encoded frames at the laptop. The paired sender omitted source IDs 153, 224, 244, 306, 383 and 393 because they fell across an IMU discontinuity. Its larger queues and slower composition and conversion establish an additional cost for the paired layout. The IMU timing differed between these independent physical runs.

The paired transport and ID audit passed for every delivered frame. The full paired run missed the 29.7 fps and zero-gap live gates. The direct run passed delivery and cadence and missed the zero-gap live gate. For both final trials, bias-corrected gyro magnitude in the commanded roll, pitch and yaw windows stayed below 0.3°/s. The logs verified real concurrent acquisition and transport. The requested operator motion sequence and visual stabilization during that sequence remain UNVERIFIED.

## Measurement boundaries

Fifteen frames at 30 fps account for 500 ms nominal lookahead before processing and transport. The sensor-to-encoder-input measurement ends at the completed Pi pipe write and includes acquisition and queueing. The laptop measurement starts on the first local UDP datagram return and ends at the first decoder observation. Observed steady rates exclude the first and last 15 submissions or decoder observations. The receiver intentionally waits 1.5 seconds for source idle before closing the decoder. This can delay the last few decode observations. Screen and cross-host latency are UNVERIFIED.

C02 remains FAIL. The accepted XYZ camera–IMU path still requires an independent C02 pass. The legacy roll-only entry point keeps its prior warp and controls.
