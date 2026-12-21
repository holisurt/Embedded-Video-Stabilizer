# XYZ C++ paired jump investigation

## Matched live evidence

The Pi sender bundle `/home/pi/project16-xyz-cpp-paired/live.ChmZzu/sender` and laptop `~/Project16-xyz-cpp/live.CYqmxf/receiver/received.ts` share SHA-256 `9d309868186520a04fdabbe18bd2c738938fbe674b4fceed4a99687e30da81d5`. The deployed source marker is `78e41d4a1cb32e8ac57b4641995d8e77e5d2833a`, and the executable SHA-256 is `38584fccfd3b91cea9c4a76417c84db213e696693baa54dfd1d464f88baf352e`. The starting branch HEAD is `782cccde8cca5876d4d8c24ef8c2b1b74a06dddd`, with the same native runtime as the deployed revision.

Strict decoding yielded 900 H.264 frames at 1920×540 and 30 FPS. Zero-based decode order, encoder output index, camera source ID and both visible panel IDs all match 0–899. PTS increases by 3000 ticks at a time base of 1/90000 s. Camera sequence numbers start at six after startup and advance by one. The output schedule and the Pi's absolute CLOCK_BOOTTIME sensor timestamps are separate clocks. The evidence directory `outputs/live.ChmZzu.UaxEpQ` contains the read-only sender copy, the five ±15-frame camera/IMU/pose joins, ten diagnostic PNGs, and all 136 requested checkerboard tracks.

| Decode step and both panel IDs | PTS (ticks) | Pi camera sensor time (ns) | Consecutive IMU IDs with long ready interval | Smoothing emission phase | Logged warp step |
| --- | --- | --- | --- | --- | --- |
| 172→173 | 516000→519000 | 13052170503000→13052203838000 | 1595→1596, 10.993 ms | segment→stream | 6.589° |
| 202→203 | 606000→609000 | 13053170316000→13053203638000 | 1794→1795, 10.034 ms | segment→segment | 3.509° |
| 351→352 | 1053000→1056000 | 13058136019000→13058169340000 | 2782→2783, 10.576 ms | segment→stream | 5.339° |
| 653→654 | 1959000→1962000 | 13068200706000→13068234028000 | 4786→4787, 10.722 ms | segment→segment | 2.775° |
| 663→664 | 1989000→1992000 | 13068533970000→13068567297000 | 4853→4854, 11.005 ms | segment→stream | 4.472° |

Each listed gap falls between the two camera timestamps after adding the configured +18 ms offset. The pose lookup support brackets at the two primary events are 1591/1592 to 1597/1598 and 4849/4850 to 4856/4857. Both frames on every listed transition have valid pose support. Frame 202 is the sole supported frame in a segment between two gaps, after 1788→1789 at 10.100 ms and before 1794→1795. It has identity correction because its clipped window contains only itself. The file `analysis/summary.json` carries the measured and smoothed quaternions, logged homography and per-frame timings. The measured and smoothed quaternion steps across independent integration references cannot be treated as physical angular velocities.

The gaps cut IMU integration, restart orientation in a fresh reference, drain the old lookahead, and clear its history. The independently clipped averages on the two sides produce different corrections even with valid pose support on both frames. At 172→173 the applied correction magnitude goes from 7.832° to 1.263°. At 663→664 it goes from 0.522° to 4.965°. The image-derived relative correction steps were 6.582° and 4.470°, respectively. The checkerboard rotation fit residual at the ten endpoint frames was 0.04–0.08 px RMS. The run had 20 active ready-time gaps, 0 invalid IMU samples, 0 IMU ID losses, and 0 invalid, bypassed or dropped camera decisions. The 33.321–33.335 ms camera steps at the five transitions are consistent with 30 FPS. The logs identify observation gaps, while the specific source of the delayed observations remains UNVERIFIED. Poll-side scheduling and sensor acquisition timestamps would be needed to distinguish acquisition from host observation delays.

At the two primary events, render FIFO depth is one on both endpoints. Per-frame wait before render goes from 450.78 to 0.05 ms and 385.80 to 0.08 ms, respectively, as the clipped and full lookahead windows release frames at different times. Pipe writes on the endpoints take 2.26→2.81 ms and 2.45→3.20 ms. Consecutive submissions are 34.26 ms apart at the first event and 113.96 ms apart at the second. FFmpeg recorded 900 frames encoded and 900 packets muxed on bcm2835-codec `/dev/video11`, with aggregate progress only. A live playback pause is possible, especially at the second event. The file itself contains a changed warp at constant PTS. Per-frame encoder completion and display presentation timing are UNVERIFIED.

## Change and regression

The shared C++ pose stream scales correction strength by a smoothstep of the distance in supported frames from the nearest internal cut, up to the existing 15-frame lookahead. At the last supported frame before and the first supported frame after a cut, the effective correction is zero and both warps equal the same crop. An isolated short segment can have weaker stabilization throughout. This is deliberate when the supported window offers little context. Startup and ordinary EOF use their original clipped-window behavior. Full windows away from a cut retain full strength. Gap classification, segment reset, frame selection, output order, +18 ms offset, 1.24× crop, and 960×540 per panel at 30 FPS retain their prior behavior. There is no interpolation across discontinuities. Both layouts share the same pose change.

The new deterministic moving-gap case in `xyz_pose_contract` failed on the old code with `warp is continuous across an IMU gap` (CTest exit 8) and passed after the change. It isolates one omitted sample in a 200 Hz synthetic constant-rate stream, preserves consecutive IDs, verifies a measured-pose reset with supported camera frames on each side, and checks that the correction is continuous at the cut and returns to its prior behavior away from it. The prior coverage of unsupported frames at the exact 10 ms boundary still passes. Host and Pi builds and CTests each passed 6/6 using the existing SDKs.

Using the live camera and active IMU ledgers and recorded startup bias, the old executable reproduces all 900 logged homographies with a maximum coefficient difference of 4.83e-13. Both replay arms use 900 synthetic black images because the original uncropped camera frames were absent from the sender bundle. Both decoded all 900 output pictures with two matching source IDs. Pose association, lookahead timestamps, measured quaternions, and frame decisions match between the replay arms. The table shows the observed panel motion alongside the calculated result of applying the fixed homography to the decoded RAW checkerboard coordinates. The post-fix checkerboard values are geometric predictions. The warp steps come from the two actual replay ledgers.

| Both source IDs | Observed RAW step | Observed STABILIZED step | Fixed board projection | Exact warp step before→after | Max warp step in 32-frame window before→after |
| --- | --- | --- | --- | --- | --- |
| 172→173 | 0.67° | 6.94° | 0.67° | 6.589°→0.000° | 6.589°→1.589° |
| 202→203 | 1.41° | 4.18° | 1.41° | 3.509°→0.000° | 3.509°→0.601° |
| 351→352 | 0.51° | 5.66° | 0.51° | 5.339°→0.000° | 5.339°→0.828° |
| 653→654 | 17.13 px | 94.15 px | 17.13 px | 2.775°→0.000° | 4.472°→1.056° |
| 663→664 | 31.81 px | 153.94 px | 31.81 px | 4.472°→0.000° | 4.472°→1.089° |

The separate sealed moving capture `capture-v2-retry` decoded 840/840 at 960×540 and 30 FPS in `--layout stabilized`. It had no segment cuts. Frame lineage, all homographies and quaternions, and decoded frame digests match the old executable exactly. The first attempt to validate that clip used `--marked` and exited 1 because host replay disables stamps by default. Strict unmarked decode and the digest comparison then passed. The paired pose-only replay was explicitly stamped for ID validation.

## Reproduction

Run these commands from the C++ worktree. Use the host and Pi SDK setup in the [runtime guide](../../docs/XYZ_CPP_RUNTIME.md#build).

```bash
art="$HOME/Project16-xyz-cpp"
evidence="$PWD/outputs/live.ChmZzu.UaxEpQ"
sender="$evidence/live.ChmZzu/sender"
out=$(mktemp -d "$PWD/outputs/live.ChmZzu-repeat.XXXXXX")
export PYTHONPATH=tests/xyz:src:. PYTHONDONTWRITEBYTECODE=1
python3 tests/xyz/inspect_jump.py "$art/live.CYqmxf/receiver/received.ts" \
  --sender "$sender" --intrinsics "$art/c01/intrinsics.json" \
  --profile "$sender/profile.json" --after 173 203 352 654 664 --out "$out/analysis"
python3 "$evidence/compare-gap.py"
```

The replay command takes `--video "$evidence/pose-input.mp4" --frames "$sender/camera.csv" --imu "$evidence/active-imu.csv" --capture "$evidence/capture.json" --profile "$sender/profile.json" --c01 "$art/c01" --layout paired --stamp yes` and a fresh `--output` per executable. The IMU ledger starts after the recorded last stationary bias sample.

## Trial deployment

The trial is `/home/pi/project16-xyz-cpp-gap-trial.j5V0wM`. It was built from `782cccde8cca5876d4d8c24ef8c2b1b74a06dddd` plus the native diff with SHA-256 `e95715f1b2d353949d95d4edf6d0754b24e634ccf10023c152f3b061dd9914d7`, stored with the local trial evidence. Trial executable SHA-256 is `fb0cb99bd5508d7cfb8140ce53ac854f83edb013117c300d95c00a799debac51`. The deployed rollback path is `/home/pi/project16-xyz-cpp-paired`. The moving-rig assessment needs the operator's roll, pitch and yaw run. Use the [receiver, FFplay and sender commands](../../docs/XYZ_CPP_RUNTIME.md#live-receiver-and-sender) with the trial directory in the sender terminal. Hold the rig stationary during bias collection and start moving after `CAMERA_STARTED`.

The paired and stabilized smoke runs were stationary and consecutive over Ethernet. Each sender and receiver exited 0. Strict decode verified H.264, 30 FPS, output IDs 0–899 and the dimensions below. Both used V3D 4.2.14.0, libyuv and bcm2835 H.264 on `/dev/video11`. Both had zero invalid frames, zero dropped frames, no camera sequence losses or FIFO overflow, and a render queue peak of 15/33. The Pi reported throttle flags `0x0` before and after each run. The trial profile matches the original deployed profile byte for byte. The original executable and bundle checksums were rechecked after the smoke runs.

| Stationary trial | Output | Captured / sent / decoded | Active IMU gaps ≥10 ms | Steady submission FPS | Render queue wait median / P95 | TS SHA-256 at both ends |
| --- | --- | --- | ---: | ---: | --- | --- |
| Paired, `smoke.j3D6u1` | 1920×540 | 900 / 900 / 900 | 7 | 30.022 | 0.053 / 0.099 ms | `d277a48bb769a20a94c56bdc5169b19e6cf91eeeae86e49709d68b34cdd97418` |
| Stabilized, `smoke.kqAPtp` | 960×540 | 900 / 900 / 900 | 0 | 30.015 | 0.050 / 0.070 ms | `7f19c9d5ae0c3a3dccb286413a7ac59550b59ba0201b5717a6d58d9d42b4a3e7` |

Steady timing uses streaming decisions with more than 490 ms of recorded lookahead, and consecutive output indices for the cadence estimate. Queue wait is `render_start_ns - ready_ns` on the Pi. The smoke logs are under `outputs/live.ChmZzu.UaxEpQ/pi-paired` and `pi-stabilized`. The host and Pi CTest invocations use `EGL_PLATFORM=surfaceless ctest --test-dir build --output-on-failure` with `LIBGL_ALWAYS_SOFTWARE=1` also set on the host.
