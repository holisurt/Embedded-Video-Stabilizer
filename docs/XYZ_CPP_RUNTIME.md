# Standalone XYZ stabilizer

`xyz_stabilizer` is a C++ executable for replay, live capture and MPEG-TS reception. The V2 experimental profile is derived from the published launcher. C01 supplies the intrinsic parameters. C02 remains FAIL.

## Build

The Linux host build requires a C++17 compiler, CMake, pkg-config, OpenCV 4 core/imgproc/calib3d development files, json-c, OpenSSL 3 libcrypto for C01 bundle integrity, EGL/GLES development files and FFmpeg/FFprobe executables. The Pi build additionally requires C++20, libcamera 0.8 development files and libyuv. FFplay is optional. Replay uses OpenCV CPU by default. Send defaults to V3D, libyuv and FFmpeg `h264_v4l2m2m`.

From the standalone worktree on the laptop:

```bash
cd "$HOME/Desktop/Embedding System/TermProject-xyz-cpp"
art="$HOME/Project16-xyz-cpp"
cmake -S native -B "$art/build-host" -DCMAKE_BUILD_TYPE=Release \
  -DEVS_BUILD_XYZ=ON -DEVS_TEST_SHADER_FAILURE=ON
cmake --build "$art/build-host" -j4
EGL_PLATFORM=surfaceless LIBGL_ALWAYS_SOFTWARE=1 \
  ctest --test-dir "$art/build-host" --output-on-failure
cmake --install "$art/build-host" --prefix "$art/dist-host"
```

On this laptop the required OpenCV and json-c runtime libraries were already installed. The build used development headers extracted locally. Before the CMake commands above, export the following environment and add `-DXYZ_OPENCV_SDK="$sdk"` to the configure invocation. For a new SDK, use `scripts/prepare_xyz_sdk.sh host "$art/host-sdk"` with an unused directory. The laptop EGL/GLES headers already come from the system.

```bash
sdk="$art/host-sdk/root"
export PKG_CONFIG_PATH="$sdk/usr/lib/$(gcc -print-multiarch)/pkgconfig"
export PKG_CONFIG_SYSROOT_DIR="$sdk"
```

The Pi deployment uses `/home/pi/project16-xyz-cpp`. To build from that directory, use the following commands. For a fresh deploy, copy `native/` and `configs/xyz-demo.json` under `source/` and copy the verified C01 validation directory to `c01/`. The local SDK was prepared with `scripts/prepare_xyz_sdk.sh pi` from the worktree, by running the script on the Pi with `$PWD/sdk` as the destination. This script uses existing package indexes and extracts development files beside the build. The Pi runtime libraries already come from its distro. On the paired-fix deploy, run the build from `/home/pi/project16-xyz-cpp-paired` and set `sdk=/home/pi/project16-xyz-cpp/sdk/root` to reuse the verified SDK.

```bash
ssh -o StrictHostKeyChecking=yes pi@10.42.0.2
cd "$HOME/project16-xyz-cpp"
sdk="$PWD/sdk/root"
export PKG_CONFIG_PATH="$sdk/usr/lib/$(gcc -print-multiarch)/pkgconfig"
export PKG_CONFIG_SYSROOT_DIR="$sdk"
cmake -S source/native -B build -DCMAKE_BUILD_TYPE=Release -DEVS_BUILD_XYZ=ON \
  -DXYZ_WITH_CAMERA=ON -DXYZ_OPENCV_SDK="$sdk" -DEVS_TEST_SHADER_FAILURE=ON
cmake --build build -j3
EGL_PLATFORM=surfaceless ctest --test-dir build --output-on-failure
cmake --install build --prefix dist
```

## Replay, parity and benchmark

Use a verified capture bundle containing the raw MP4, camera ledger, IMU ledger and its capture bias. The video must be 960×540 at 30 FPS and carry one image per queued camera row. The runtime preserves integer nanosecond timestamps and source IDs in `frames.csv`. The output video uses CFR timestamps in output order. Each paired replay view uses the same rectification and 1.24× center crop. The RAW view omits the stabilization rotation. With `--dump yes`, every retained output has a pre-encode stabilized BGRA plane and one mask byte per pixel, 255 for valid and 0 for invalid. The dump precedes labels and I420 conversion.

```bash
cd "$HOME/Desktop/Embedding System/TermProject-xyz-cpp"
art="$HOME/Project16-xyz-cpp"
capture="$art/capture-v2-retry"
profile="$PWD/configs/xyz-demo.json"
run=$(mktemp -d "$art/replay.XXXXXX")
(cd "$capture" && sha256sum --strict -c SHA256SUMS)

"$art/dist-host/bin/xyz_stabilizer" replay \
  --video "$capture/raw.mp4" --frames "$capture/frames.csv" \
  --imu "$capture/imu.csv" --capture "$capture/capture.json" \
  --profile "$profile" --c01 "$art/c01" --layout paired --dump yes --output "$run/cpp"

export PYTHONPATH=src:. PYTHONDONTWRITEBYTECODE=1
python3 tests/xyz/compare_runtime.py python --profile "$profile" \
  --capture "$capture" --c01 "$art/c01" --dump --output "$run/python"
python3 tests/xyz/compare_runtime.py compare "$run/python" "$run/cpp" --pixels
python3 tests/xyz/compare_runtime.py decode "$run/cpp/stabilized.mp4" \
  --ledger "$run/cpp/frames.csv" --panels 2 --marked
ffplay "$run/cpp/stabilized.mp4"
```

For performance, use `--layout stabilized` on C++, omit the dump and run both with `--pace unpaced`, then again with `--pace realtime` and fresh output paths. On the Pi, copy the baseline `src/` and `scripts/` from the released commit plus `tests/xyz/compare_runtime.py` into the independent benchmark tree. Run from that tree with `PYTHONPATH=src:.`. Give both arms `--backend v3d --encoder hardware --i420 libyuv`. The Python arm additionally needs `--library /home/pi/project16-xyz-cpp/build/libevs_gpu.so`. Use the same capture, profile and C01 for both. Save per-frame results and summarize with:

```bash
python3 tests/xyz/compare_runtime.py timing "$run/python" "$run/cpp"
```

The synthetic fixture is generated by `compare_runtime.py fixture --profile "$profile" --output "$run/synthetic"`. Run the two replay arms on that directory, then run `compare --pixels` and `synthetic-contract` on the native output. The fixture uses an artificial video pattern for pre-encode sampling and deterministic, independently labeled gyro rates for stationary, roll, pitch, yaw and combined XYZ. The fixed offset, exact gap threshold, startup/end support and tail shortening have additional native unit coverage.

## Live receiver and sender

Start the laptop receiver on the demo Ethernet interface and wait for `READY`. Every datagram from the configured source is recorded before optional forwarding. The receiver exits after 1.5 seconds of source idle by default.

```bash
art="$HOME/Project16-xyz-cpp"
run=$(mktemp -d "$art/live.XXXXXX")
"$art/dist-host/bin/xyz_stabilizer" receive --bind-ip 10.42.0.1 \
  --source-ip 10.42.0.2 --port 5610 --preview-port 5611 --output "$run/receiver"
```

Open the viewer in another laptop terminal:

```bash
ffplay -hide_banner -loglevel warning -flags low_delay -probesize 32768 \
  -analyzeduration 100000 -sync ext 'udp://127.0.0.1:5611?fifo_size=4096&overrun_nonfatal=1'
```

Start the Pi sender from the paired-fix deployment once the receiver is ready. Hold the rig stationary during `BIAS_STATIONARY`. Start moving the rig after `CAMERA_STARTED`. The RAW and STABILIZED views carry the same source ID and use the same C01 rectification and center crop.

```bash
ssh -tt -o StrictHostKeyChecking=yes pi@10.42.0.2
cd "$HOME/project16-xyz-cpp-paired"
run=$(mktemp -d "$PWD/live.XXXXXX")
EGL_PLATFORM=surfaceless dist/bin/xyz_stabilizer send \
  --profile source/configs/xyz-demo.json --c01 c01 --seconds 30 --layout paired \
  --source-ip 10.42.0.2 --destination-ip 10.42.0.1 --port 5610 --output "$run/sender"
```

Set `--layout stabilized` for a single 960×540 panel. To return to the previous C++ deploy, use `cd "$HOME/project16-xyz-cpp"` and `--layout stabilized` with a fresh output directory. Run one sender at a time so that it can acquire the camera and IMU.

Afterward, `ffprobe -v error -count_frames -select_streams v:0 -show_streams "$run/receiver/received.ts"` reports decoded frames on the laptop. The Pi's local `sent.ts` permits a byte comparison with the receiver TS. `encoder-progress.txt` gives aggregate FFmpeg progress and `encoder.log` identifies the device and driver. `datagrams.csv` records laptop CLOCK_BOOTTIME observations. Pi sensor timestamps use Pi CLOCK_BOOTTIME. Display latency needs its own measurement.

To return to the release demo, let the C++ sender end and close FFplay with `q`. Start the release receiver on ports 5600 and 5601 and launch the original V2 sender from its existing deploy path. On the laptop:

```bash
cd "$HOME/Desktop/Embedding System/TermProject-xyz-cpp"
out=$(mktemp -d "$HOME/Project16-xyz-cpp/legacy.XXXXXX")
PYTHONPATH=src:. PYTHONDONTWRITEBYTECODE=1 python3 -m scripts.experimental_xyz receive \
  --bind-ip 10.42.0.1 --source-ip 10.42.0.2 --port 5600 --preview-port 5601 \
  --expected-frames 420 --output "$out/receiver"
```

Use the viewer command above with UDP port 5601. The original release launcher is available on the Pi at `/tmp/project16_v2_live.py`. The released procedure copies it from the verified ZIP if that temporary file is missing. Launch it from the original deploy:

```bash
ssh -tt -o StrictHostKeyChecking=yes pi@10.42.0.2 \
  'cd /home/pi/project16-day3/experimental-xyz.pNSrKVqQ &&
   PYTHONPATH=src:. PYTHONDONTWRITEBYTECODE=1 EGL_PLATFORM=surfaceless EVS_I420_BACKEND=libyuv \
   python3 /tmp/project16_v2_live.py'
```

## Clocks, geometry and observation boundaries

- Subtract the stationary bias in native IMU coordinates. Multiply the column vector by the release's R_CI to enter camera coordinates. Camera +X points right, +Y down and +Z forward. Map IMU ready time to the camera clock with +18 ms. Integrate the negative trapezoidal body rate by left-multiplying the Hamilton wxyz world-to-camera quaternion.
- Reset pose to identity at the start of a supported IMU segment. A 10 ms interval, missing IMU ID or invalid/saturated sample breaks support. Interpolate within one segment. An exact sample needs a supported neighbor. Drain the previous segment with a clipped window and omit frames without a pose from stabilization and encoding.
- Align window quaternions to the measured hemisphere. Average and normalize across ±15 associated camera frames with clipped edges. With strength 1, the result is the normalized mean orientation. Compute the forward homography as `crop × K × R_smooth × transpose(R_measured) × inverse(K)` on the rectified raster. CPU and GLES sample using the inverse and validate source support.
- The render FIFO holds up to 33 decisions. Replay throttles the producer when it fills. Live reports overflow along with source frame ID, phase and queue depth. `frames.csv` includes `render_queue_depth` immediately before each dequeue. Camera ingress holds 24 frames, and the native IMU acquisition FIFO holds 1024 samples. Each thread that owns EGL performs its own context setup and cleanup.
- `arrival_ns` and `latest_arrival_ns` mark arrival of a retained frame and its last contributing future frame. Per-frame hold is their difference. Per-frame outside-lookahead latency is `submitted_ns - latest_arrival_ns`. Both terms use the current process clock. Original input `sensor_ns` and `observed_ns` belong to the saved capture during replay, and the replay runner uses those clocks only to schedule events and report the original lookahead span.
- The summary uses contiguous output cadence and stream frames with an approximately full future window. The host replay decoder is part of the measured run. Unpaced replay fills bounded queues and has no physical 500 ms wall-clock wait. Real-time replay paces admissions from recorded callback and IMU availability times. Frame-level pipe completion is separate from FFmpeg encoding and receiver datagrams. RSS is the kernel's process peak. FFmpeg child peak is reported separately.

[Runtime results](../reports/handoff/XYZ-CPP-RUNTIME.md) · [Paired live performance and regression tests](../reports/handoff/XYZ-CPP-PAIRED.md)
