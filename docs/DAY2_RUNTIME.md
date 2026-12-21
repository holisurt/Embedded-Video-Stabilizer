# Hybrid runtime and deployment

## Build and deployment

Apply a profile as a TOML overlay for offline commands or select a named profile with `hybrid --profile`. Defaults are 640×360 at 1 Mbps, 960×540 at 2 Mbps and 1280×720 at 4 Mbps, all at 30 FPS. The gyro and orientation defaults remain 200 Hz, 15 future frames, strength 0.5, zoom 1.15 and capacity 24. Live rotation is 180° by default. Synthetic intrinsics are generated for the exact resolution. A change of physical camera resolution or sensor crop requires its own measured intrinsics or a documented scaling transform.

Use the confirmed SSH account and host key. Check the local Git status, then deploy a reviewed committed archive into a fresh `~/project16-day2/run.*` directory. The scoped archive omits device evidence and generated files. The deployment script verifies the board string, captures inventory, checks dependencies and builds/tests on the Pi. It records the archived revision in `outputs/source-revision.txt`.

```bash
./scripts/deploy_pi_day2.sh pi@raspberrypi.local
```

The deploy command requires non-interactive key authentication. Use the operator-confirmed hostname or IP with its verified host key. If the Pi lacks EGL development packages, collect exact missing `pkg-config`/header evidence before requesting any package installation. The script leaves system packages, SSH policy and boot configuration under operator control. With approval for the package downloads, add `--local-sdk` to deployment or run `./scripts/build_pi_day2.sh --local-sdk` inside the deployment. This extracts `libegl-dev`, `libgles-dev` and the `libgl-dev` header dependency into `outputs/sdk-download` and links against the Pi's existing EGL/GLES runtime libraries. It requires no sudo, and was used for the Day 2 Pi build.

The manual native build works on either architecture with C++17, CMake and EGL/GLES development files:

```bash
cmake -S native -B build/day2 -DCMAKE_BUILD_TYPE=Release
cmake --build build/day2 -j2
ctest --test-dir build/day2 --output-on-failure
EVS_NATIVE_LIBRARY=build/day2/libevs_gpu.so ./scripts/smoke_test_host.sh
```

Use `EVS_REQUIRE_V3D=1` for the Python bridge test when executing it on the Pi. Only the standalone native CTest and explicit host GLes diagnostics permit a non-V3D renderer. Runtime live and hardware encode paths always require V3D where warping is enabled.

## Pi demonstrations

Run from the deployment directory. The following steps use the debug profile and fresh local dataset/output directories.

```bash
export PYTHONPATH="$PWD/src"
python3 -m embedded_video_stabilizer.offline --overlay configs/360p.toml generate data/demo360 --scenario shake --seconds 5
python3 -m embedded_video_stabilizer.hybrid --profile 360p equivalence outputs/demo360-equivalence
python3 -m embedded_video_stabilizer.hybrid --profile 360p encoder-marker outputs/demo360-marker
python3 -m embedded_video_stabilizer.hybrid --profile 360p run SYNTHETIC_REPLAY outputs/demo360-synth --dataset data/demo360 --paced
python3 -m embedded_video_stabilizer.hybrid --profile 360p synthetic-check data/demo360 outputs/demo360-synth
python3 -m embedded_video_stabilizer.hybrid --profile 360p run LIVE_BYPASS outputs/demo360-bypass --seconds 5 --without-encoder
python3 -m embedded_video_stabilizer.hybrid --profile 360p run LIVE_DIAGNOSTIC_WARP outputs/demo360-diagnostic --seconds 5
python3 -m embedded_video_stabilizer.hybrid --profile 360p run LIVE_DIAGNOSTIC_WARP outputs/demo360-overload --seconds 5 --overload-ms 90
```

For a short independent camera or IMU test, add `--sensors camera` or `--sensors imu --without-encoder` to a new LIVE_BYPASS run. Start stationary to estimate a gyro bias. The bias segment uses a one-second warmup and 200 consecutive observations. Mean accelerometer magnitude must be 0.65–1.35g with std ≤0.08g, mean rate magnitude ≤0.35 rad/s and gyro per-axis std ≤0.015 rad/s. Stationarity remains a procedural prerequisite. Data-ready observation is the operational timestamp proxy. The raw CSV records the observation, read start, read end, signed register counts and converted rates. No physical sample timestamp is available from this polling method.

`LIVE_DIAGNOSTIC_WARP` uses a deterministic +23 px, +11 px translation and burns its uncalibrated warning into video/preview. `LIVE_BYPASS` performs acquisition with optional transport and suppresses motion correction. `LIVE_CALIBRATED_STABILIZATION` exits 2 and remains blocked in this build. The guard also rejects synthetic calibration in that mode.

## Performance and HDMI

Run a short matrix first, then the 30-second matrix. When a profile passes, run the 120-second sustained live workload separately with the same configuration.

```bash
./scripts/benchmark_pi_day2.sh quick 5
./scripts/benchmark_pi_day2.sh sustained 30
python3 -m embedded_video_stabilizer.hybrid --profile 720p run LIVE_DIAGNOSTIC_WARP outputs/720p-120s --seconds 120
```

The script records all attempted commands with exit codes, per-stage logs and `matrix.csv`. It progresses 360p → 540p → 720p and preserves any failures. Substitute the highest validated profile for the 120-second command if the target fails. Startup, steady delta statistics, EOF drain, sensor and stage rows, FFmpeg log, stream inspection and process/child RSS are saved locally. CPU percentage uses one logical core as the denominator. FFmpeg progress observations every 0.5 seconds estimate steady encoded output cadence using monotonic host time. They are aggregate software-observation timestamps. Exact per-frame hardware completion latency is unmeasured. Thermal checks bracket each workload. Independent diagnostic samples are 190–210 Hz for IMU. Interpret rates, timing gaps and overruns for concurrent runs using their recorded settings and duration.

`LIVE_BYPASS --sensors camera --without-encoder --direct-preview` uses Picamera2 DRM preview and needs an active HDMI display. For processed HDMI, add `--preview` to the diagnostic workflow. This requires an available FFplay build with SDL KMSDRM support and permission to use a DRM seat. Diagnostic preview holds at most one private pending BGRA frame and counts preview drops separately. For playback on the configured console:

```bash
SDL_VIDEODRIVER=kmsdrm ffplay -fs -autoexit outputs/demo360-synth/stabilized.mp4
```

Compare a fresh run with `--preview` against one without it and ask the operator to verify visible motion, orientation and label on the monitor. If the display stack or micro-HDMI connection is unavailable, play the verified MP4 on the host and retain logs. Host playback cannot verify Pi HDMI.

## Sources for the acquisition boundary

- Picamera2 format names describe little-endian BGRX for XRGB8888. Stride and frame size must be read after configuration. [Picamera2 manual](https://pip-assets.raspberrypi.com/categories/652-raspberry-pi-camera-module-2/documents/RP-008156-DS-7-picamera2-manual.pdf#page=21)
- Libcamera documents SensorTimestamp on CLOCK_BOOTTIME and describes first-row exposure. A Raspberry Pi maintainer describes observation at CSI start of frame on Raspberry Pi. Preserve exposure and timestamp event provenance and avoid treating this clock agreement as physically verified time alignment. [Libcamera control schema](https://github.com/raspberrypi/libcamera/blob/main/src/libcamera/control_ids_core.yaml) · [Raspberry Pi timestamp discussion](https://github.com/raspberrypi/picamera2/issues/821)
