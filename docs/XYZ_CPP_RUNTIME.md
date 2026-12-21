# C++ XYZ runtime

`xyz_stabilizer` is a C++ executable for replay, live capture and MPEG-TS reception. Build from the checkout you intend to run. The paired crop reference is tag `cpp-xyz-paired-crop` at `68e71d35a1c60f91697508de061fcdb3f36662fd`. The older `Project16-XYZ-Cpp-Runtime.tar.gz` identifies `0f6f1be0e02f981f79fddc482768ac6486400217` in `SOURCE-REVISION.txt`, before the paired crop and gap transition changes. The profile comes from the published Python XYZ launcher. C01 supplies the intrinsic parameters. C02 remains **FAIL**.

## Prepare the release inputs

Run the laptop commands from the root of your checkout. Build and CTest use the checked-out source. Sender and replay additionally require the sealed C01 bundle. The receiver needs only the executable. Repository access is required for both the source and the existing C01 asset.

On the laptop, extract just the C01 validation directory from the previously published deployment archive. Keep the release checkout separate from the build and calibration files.

```bash
art="$HOME/Project16-xyz-cpp"
mkdir -p "$art"
inputs=$(mktemp -d "$art/c01-release.XXXXXX")
gh release download project16-demo-20261218 \
  --repo holisurt/Embedded-Video-Stabilizer \
  --pattern experimental-xyz-bounded.tar --dir "$inputs"
(
  set -e
  cd "$inputs"
  printf '%s  experimental-xyz-bounded.tar\n' 04d643e231f9dec8c07ea907cf3ae5b5b7db696952af86515d9fdbc0dfcd5d56 |
    sha256sum -c -
  tar -xf experimental-xyz-bounded.tar ./c01/validation
  cd c01/validation
  printf '%s  SHA256SUMS\n' 08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f |
    sha256sum -c -
  sha256sum --strict -c SHA256SUMS
) || exit 1
c01="$inputs/c01/validation"
```

Live capture on a different camera or rig still requires the supported camera signature and hardware. The supplied calibration and experimental profile describe the tested rig. Replay also uses a separate raw recording and its camera, gyro and bias ledgers. The 840-frame `capture-v2-retry` bundle is a separate project handoff input outside Git and the demo TAR/ZIP. Obtain the entire directory from the project operator, including `SHA256SUMS`, and place it at `$art/capture-v2-retry`. The manifest SHA-256 is `29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad`. The profile records this digest and the launcher digest. C++ validates C01 in the runtime. Verify the capture and launcher externally before claiming release parity. A player-ready MP4 from the course ZIP cannot supply the raw capture ledgers.

To audit the Python XYZ launcher's provenance or recover it for rollback, use `Project16-V2-XYZ-Release.zip` from the private release `v2-xyz-demo`. Run these from the checkout root. The harness requires Python 3.11+, NumPy and OpenCV.

```bash
release=$(mktemp -d "$art/python-xyz-release.XXXXXX")
gh release download v2-xyz-demo --repo holisurt/Embedded-Video-Stabilizer \
  --pattern Project16-V2-XYZ-Release.zip --dir "$release"
(
  set -e
  cd "$release"
  printf '%s  Project16-V2-XYZ-Release.zip\n' d7f22be0f48b15c1f1f68e61b20f7ab9419eafcc1feaaaef4d3d7379d30 |
    sha256sum -c -
  unzip -j Project16-V2-XYZ-Release.zip '*project16_v2_live.py' -d .
  printf '%s  project16_v2_live.py\n' 2b8048aff8b5524c183a48d4fcb9c48c799aed7a18e61fb93766ae0d54e3858f |
    sha256sum -c -
) || exit 1
launcher="$release/project16_v2_live.py"
PYTHONPATH=src:. python3 tests/xyz/compare_runtime.py provenance \
  --profile configs/xyz-demo.json --launcher "$launcher"
```

## Build

The Linux host build requires a C++17 compiler, CMake, pkg-config, OpenCV 4 core/imgproc/calib3d development files, json-c, OpenSSL 3 libcrypto for C01 bundle integrity, EGL/GLES development files and FFmpeg/FFprobe executables. The Pi build additionally requires C++20, libcamera 0.8 development files and libyuv. FFplay is optional. Replay uses OpenCV CPU by default. Send defaults to V3D, libyuv and FFmpeg `h264_v4l2m2m`.

On a Debian-family host, the [README package command](../README.md#clone-get-c01-and-build-on-linux) installs the development dependencies. Run CMake from the checkout root with those dependencies or a compatible SDK.

```bash
art="$HOME/Project16-xyz-cpp"
mkdir -p "$art"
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

## Build on Raspberry Pi 4

For a fresh Pi deployment, copy the source, SDK helper and verified C01 bundle from the laptop. Run this from the checkout root with the verified `c01` variable from above. The example creates a fresh `~/project16-xyz-cpp-crop` on the demo Pi. Use its verified SSH host key.

```bash
stage=$(mktemp -d "$art/pi-source.XXXXXX")
mkdir -p "$stage/source/configs" "$stage/source/scripts"
cp -a native "$stage/source/"
cp configs/xyz-demo.json "$stage/source/configs/"
cp scripts/prepare_xyz_sdk.sh "$stage/source/scripts/"
cp -a "$c01" "$stage/c01"
tar -C "$stage" -cf - source c01 |
  ssh -F /dev/null -o StrictHostKeyChecking=yes pi@10.42.0.2 \
    'set -eu; deploy="$HOME/project16-xyz-cpp-crop"; mkdir "$deploy"; tar -xf - -C "$deploy"'
```

Build on the Pi with CMake, pkg-config, a C++20-capable compiler, FFmpeg with `h264_v4l2m2m` and matching runtime libraries from its distribution. The SDK helper expects OpenCV 4.10, libcamera 0.8 and the distro runtime SONAMEs listed in the script. The SDK helper downloads matching development packages from the existing package indexes and extracts them locally. An existing compatible SDK can be reused by setting `sdk` to its `root` directory and skipping the preparation command.

```bash
ssh -F /dev/null -o StrictHostKeyChecking=yes pi@10.42.0.2
cd "$HOME/project16-xyz-cpp-crop"
(
  set -e
  cd c01
  printf '%s  SHA256SUMS\n' 08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f |
    sha256sum -c -
  sha256sum --strict -c SHA256SUMS
) || exit 1
bash source/scripts/prepare_xyz_sdk.sh pi "$PWD/sdk"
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

From the laptop checkout root, use a verified capture bundle containing the raw MP4, camera ledger, IMU ledger and its capture bias. The video must be 960×540 at 30 FPS and carry one image per queued camera row. The runtime preserves integer nanosecond timestamps and source IDs in `frames.csv`. The output video uses CFR timestamps in output order. Paired replay uses shared rectification and 1.24× base framing, followed by a fixed crop of 832×468 at (64, 36) rescaled to 960×540 per panel. The RAW view omits the stabilization rotation. The renderer folds the extra crop into both sampling transforms and records the STABILIZED output homography and valid pixel count in `frames.csv`. With `--dump yes`, the BGRA and mask dumps use the final STABILIZED geometry before labels and I420 conversion. Use `--layout stabilized` for pixel parity against the Python reference at the base framing.

```bash
art="$HOME/Project16-xyz-cpp"
capture="$art/capture-v2-retry"
profile="$PWD/configs/xyz-demo.json"
(
  set -e
  cd "$capture"
  printf '%s  SHA256SUMS\n' 29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad |
    sha256sum -c -
  sha256sum --strict -c SHA256SUMS
) || exit 1
run=$(mktemp -d "$art/replay.XXXXXX")

"$art/dist-host/bin/xyz_stabilizer" replay \
  --video "$capture/raw.mp4" --frames "$capture/frames.csv" \
  --imu "$capture/imu.csv" --capture "$capture/capture.json" \
  --profile "$profile" --c01 "$c01" --layout stabilized --dump yes --output "$run/cpp"

export PYTHONPATH=src:. PYTHONDONTWRITEBYTECODE=1
python3 tests/xyz/compare_runtime.py python --profile "$profile" \
  --capture "$capture" --c01 "$c01" --dump --output "$run/python"
python3 tests/xyz/compare_runtime.py compare "$run/python" "$run/cpp" --pixels
python3 tests/xyz/compare_runtime.py decode "$run/cpp/stabilized.mp4" \
  --ledger "$run/cpp/frames.csv" --panels 1
"$art/dist-host/bin/xyz_stabilizer" replay \
  --video "$capture/raw.mp4" --frames "$capture/frames.csv" \
  --imu "$capture/imu.csv" --capture "$capture/capture.json" \
  --profile "$profile" --c01 "$c01" --layout paired --output "$run/paired"
python3 tests/xyz/compare_runtime.py decode "$run/paired/stabilized.mp4" \
  --ledger "$run/paired/frames.csv" --expected 840 --panels 2 --marked
ffplay "$run/paired/stabilized.mp4"
```

For performance, use `--layout stabilized` on C++, omit the dump and run both with `--pace unpaced`, then again with `--pace realtime` and fresh output paths. On the Pi, copy the baseline `src/` and `scripts/` from the released commit plus `tests/xyz/compare_runtime.py` into the independent benchmark tree. Run from that tree with `PYTHONPATH=src:.`. Give both arms `--backend v3d --encoder hardware --i420 libyuv`. Point the Python arm to the installed library using `--library "$HOME/project16-xyz-cpp-crop/dist/lib/libevs_gpu.so"` for the deployment above. Use the same capture, profile and C01 for both. Save per-frame results and summarize with:

```bash
python3 tests/xyz/compare_runtime.py timing "$run/python" "$run/cpp"
```

Generate the discontinuity fixture with `python3 tests/xyz/compare_runtime.py fixture --profile "$profile" --output "$run/synthetic"`. Replay that directory with the same C++ invocation, using `$run/synthetic` as the capture and a fresh output directory. Run `python3 tests/xyz/compare_runtime.py synthetic-contract <native-output>`. For this fixture, the C++ correction fades around discontinuities and the Python reference retains its original smoothing. Exact cross-language pose and pixel parity around those segment edges fails on the paired crop tag. Use the sealed continuous recording above for cross-language parity. The fixture uses an artificial video pattern for pre-encode sampling and deterministic, independently labeled gyro rates for stationary, roll, pitch, yaw and combined XYZ. The fixed offset, exact gap threshold, startup/end support and tail shortening have additional native unit coverage.

## Live receiver and sender

Use the established demo Ethernet addresses below, or substitute the actual laptop and Pi addresses in both commands. Open the Pi and viewer terminals in advance. Start the laptop receiver and wait for `READY`. Every datagram from the configured source is recorded before optional forwarding. The receiver exits after 1.5 seconds of source idle by default.

```bash
art="$HOME/Project16-xyz-cpp"
rx=$(mktemp -d "$art/live.XXXXXX")
printf 'Recording to %s\n' "$rx/receiver/received.ts"
"$art/dist-host/bin/xyz_stabilizer" receive --bind-ip 10.42.0.1 \
  --source-ip 10.42.0.2 --port 5610 --preview-port 5611 --startup-ms 120000 \
  --output "$rx/receiver"
```

Open the viewer in another laptop terminal:

```bash
ffplay -hide_banner -loglevel warning -flags low_delay -probesize 32768 \
  -analyzeduration 100000 -sync ext 'udp://127.0.0.1:5611?fifo_size=4096&overrun_nonfatal=1'
```

In the Pi SSH terminal, start the sender from the new deployment once the receiver is ready. On the tested rig the pre-existing crop-trial deployment is `/home/pi/project16-xyz-cpp-crop-trial.qN3wlr`. Hold the rig stationary during `BIAS_STATIONARY`. Start moving the rig after `CAMERA_STARTED`. The RAW and STABILIZED views carry the same source ID and each receives the fixed crop before labeling, composition and encoding. FFplay displays the full stream with its normal input settings.

```bash
cd "$HOME/project16-xyz-cpp-crop"
tx=$(mktemp -d "$PWD/live.XXXXXX")
EGL_PLATFORM=surfaceless dist/bin/xyz_stabilizer send \
  --profile source/configs/xyz-demo.json --c01 c01 --seconds 30 --layout paired \
  --source-ip 10.42.0.2 --destination-ip 10.42.0.1 --port 5610 --output "$tx/sender"
```

Set `--layout stabilized` for a single 960×540 panel at the base framing. To return to the gap-trial deployment with the original paired framing, use `cd "$HOME/project16-xyz-cpp-gap-trial.j5V0wM"` and a fresh output directory. Run one sender at a time so that it can acquire the camera and IMU. [Crop trial and verification](../reports/handoff/XYZ-CPP-PAIRED-CROP.md)

In the laptop receiver terminal afterward, `ffprobe -v error -count_frames -select_streams v:0 -show_streams "$rx/receiver/received.ts"` reports decoded frames on the laptop. The Pi's `$tx/sender/sent.ts` permits a byte comparison with the receiver TS. `encoder-progress.txt` gives aggregate FFmpeg progress and `encoder.log` identifies the device and driver. `datagrams.csv` records laptop CLOCK_BOOTTIME observations. Pi sensor timestamps use Pi CLOCK_BOOTTIME. Display latency needs its own measurement.

## Roll back to the Python XYZ demo

To return to the release demo, let the C++ sender end and close FFplay with `q`. Start the release receiver on ports 5600 and 5601 and launch the released Python XYZ sender from its existing deploy path. Run the receiver from the laptop checkout root:

```bash
art="$HOME/Project16-xyz-cpp"
mkdir -p "$art"
out=$(mktemp -d "$art/legacy.XXXXXX")
PYTHONPATH=src:. PYTHONDONTWRITEBYTECODE=1 python3 -m scripts.experimental_xyz receive \
  --bind-ip 10.42.0.1 --source-ip 10.42.0.2 --port 5600 --preview-port 5601 \
  --expected-frames 420 --output "$out/receiver"
```

Use the viewer command above with UDP port 5601. The original release launcher is available on the Pi at `/tmp/project16_v2_live.py`. If the temporary file is absent, recover the verified launcher from the original Python XYZ handoff package and transfer it to that path. The earlier Python demo profile and ports are described in the [Python XYZ runbook](EXPERIMENTAL_XYZ.md). Launch it from the original deploy:

```bash
ssh -tt -o StrictHostKeyChecking=yes pi@10.42.0.2 \
  'cd /home/pi/project16-day3/experimental-xyz.pNSrKVqQ &&
   PYTHONPATH=src:. PYTHONDONTWRITEBYTECODE=1 EGL_PLATFORM=surfaceless EVS_I420_BACKEND=libyuv \
   python3 /tmp/project16_v2_live.py'
```

## Clocks, geometry and observation boundaries

- Subtract the stationary bias in native IMU coordinates. Multiply the column vector by the release's R_CI to enter camera coordinates. Camera +X points right, +Y down and +Z forward. Map IMU ready time to the camera clock with +18 ms. Integrate the negative trapezoidal body rate by left-multiplying the Hamilton wxyz world-to-camera quaternion.
- Reset pose to identity at the start of a supported IMU segment. A 10 ms interval, missing IMU ID or invalid/saturated sample breaks support. Interpolate within one segment. An exact sample needs a supported neighbor. Drain the previous segment with a clipped window and omit frames without a pose from stabilization and encoding.
- Align window quaternions to the measured hemisphere. Average and normalize across ±15 associated camera frames with clipped edges. At an internal IMU discontinuity, scale correction strength with a smoothstep over the existing 15 supported frames on either side. The nearest supported frame on each side uses the shared RAW crop. The startup and ordinary end-of-stream windows use the configured strength. Compute the forward homography as `crop × K × R_smooth × transpose(R_measured) × inverse(K)` on the rectified raster. CPU and GLES sample using the inverse and validate source support. [Paired motion investigation](../reports/handoff/XYZ-CPP-PAIRED-JUMP.md)
- The render FIFO holds up to 33 decisions. Replay throttles the producer when it fills. Live reports overflow along with source frame ID, phase and queue depth. `frames.csv` includes `render_queue_depth` immediately before each dequeue. Camera ingress holds 24 frames, and the native IMU acquisition FIFO holds 1024 samples. Each thread that owns EGL performs its own context setup and cleanup.
- `arrival_ns` and `latest_arrival_ns` mark arrival of a retained frame and its last contributing future frame. Per-frame hold is their difference. Per-frame outside-lookahead latency is `submitted_ns - latest_arrival_ns`. Both terms use the current process clock. Original input `sensor_ns` and `observed_ns` belong to the saved capture during replay, and the replay runner uses those clocks only to schedule events and report the original lookahead span.
- The summary uses contiguous output cadence and stream frames with an approximately full future window. The host replay decoder is part of the measured run. Unpaced replay fills bounded queues and has no physical 500 ms wall-clock wait. Real-time replay paces admissions from recorded callback and IMU availability times. Frame-level pipe completion is separate from FFmpeg encoding and receiver datagrams. RSS is the kernel's process peak. FFmpeg child peak is reported separately.

[Runtime results](../reports/handoff/XYZ-CPP-RUNTIME.md) · [Paired live performance and regression tests](../reports/handoff/XYZ-CPP-PAIRED.md)
