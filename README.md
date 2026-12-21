# Project 16 · Embedded Video Stabilizer

## C++ XYZ runtime

`native/xyz/` contains `xyz_stabilizer` for three-axis replay, live send on Raspberry Pi 4 and UDP receive on the laptop. The paired crop reference is tag `cpp-xyz-paired-crop` at `68e71d3`. The older `Project16-XYZ-Cpp-Runtime.tar.gz` contains `0f6f1be`, before the paired crop and gap transition changes. Build the binary from Git.

### Clone, get C01 and build on Linux

Use an account with access to the private project. Run the following in Bash. On Debian-family hosts with packaged OpenCV 4 and OpenSSL 3, the package command is for machines that need these dependencies. The runbook covers reuse of a compatible local SDK. [Build options](docs/XYZ_CPP_RUNTIME.md#build)

```bash
git clone git@github.com:holisurt/Embedded-Video-Stabilizer.git
cd Embedded-Video-Stabilizer
# Use the checked-out source, or pin the published reference:
# git switch --detach cpp-xyz-paired-crop
sudo apt-get install build-essential cmake pkg-config git gh ffmpeg \
  libopencv-dev libjson-c-dev libssl-dev libegl-dev libgles-dev
gh auth status

art="$HOME/Project16-xyz-cpp"
mkdir -p "$art"
inputs=$(mktemp -d "$art/c01-release.XXXXXX")
gh release download project16-demo-20261218 --repo holisurt/Embedded-Video-Stabilizer \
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

cmake -S native -B "$art/build-host" -DCMAKE_BUILD_TYPE=Release \
  -DEVS_BUILD_XYZ=ON -DEVS_TEST_SHADER_FAILURE=ON
cmake --build "$art/build-host" -j4
EGL_PLATFORM=surfaceless LIBGL_ALWAYS_SOFTWARE=1 \
  ctest --test-dir "$art/build-host" --output-on-failure
cmake --install "$art/build-host" --prefix "$art/dist-host"
```

### Replay a sealed capture

Obtain the separate `capture-v2-retry` bundle from the project handoff and place it under `$art`. It contains the raw MP4, camera and IMU ledgers, capture bias and `SHA256SUMS`. [Inputs and checksums](docs/XYZ_CPP_RUNTIME.md#prepare-the-release-inputs)

```bash
capture="$art/capture-v2-retry"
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
  --profile "$PWD/configs/xyz-demo.json" --c01 "$c01" \
  --layout paired --output "$run/paired"
ffplay "$run/paired/stabilized.mp4"
```

Use `--layout stabilized --output "$run/stabilized"` for a single 960×540 panel. Paired produces 1920×540 with crop-matched RAW and STABILIZED panels. Each output directory contains `stabilized.mp4` and the source frame ledger `frames.csv`.

### Live on Raspberry Pi 4

Prepare the Pi with the same checked-out source and C01 bundle. The runbook gives the staging commands and native camera build with `XYZ_WITH_CAMERA=ON`. This example uses laptop Ethernet `10.42.0.1` and Pi `10.42.0.2`. Open all three terminals before starting. [Pi build](docs/XYZ_CPP_RUNTIME.md#build-on-raspberry-pi-4) · [Live runbook](docs/XYZ_CPP_RUNTIME.md#live-receiver-and-sender)

1. Laptop receiver. Wait for `READY`. It saves the stream at the printed path and forwards a copy to loopback.

   ```bash
   art="$HOME/Project16-xyz-cpp"
   rx=$(mktemp -d "$art/live.XXXXXX")
   printf 'Recording to %s\n' "$rx/receiver/received.ts"
   "$art/dist-host/bin/xyz_stabilizer" receive --bind-ip 10.42.0.1 \
     --source-ip 10.42.0.2 --port 5610 --preview-port 5611 --startup-ms 120000 \
     --output "$rx/receiver"
   ```

2. Laptop viewer. FFplay listens on UDP loopback port 5611.

   ```bash
   ffplay -hide_banner -loglevel warning -flags low_delay -probesize 32768 \
     -analyzeduration 100000 -sync ext 'udp://127.0.0.1:5611?fifo_size=4096&overrun_nonfatal=1'
   ```

3. Pi sender. With the Pi terminal open in the staged build, send to laptop UDP port 5610. Hold the rig still at `BIAS_STATIONARY`. Begin motion after `CAMERA_STARTED`.

   ```bash
   cd "$HOME/project16-xyz-cpp-crop"
   tx=$(mktemp -d "$PWD/live.XXXXXX")
   EGL_PLATFORM=surfaceless dist/bin/xyz_stabilizer send \
     --profile source/configs/xyz-demo.json --c01 c01 --seconds 30 --layout paired \
     --source-ip 10.42.0.2 --destination-ip 10.42.0.1 --port 5610 --output "$tx/sender"
   ```

Use `--layout stabilized` for the single-panel live view. The receiver writes `received.ts` even if the viewer is closed. The Pi writes `$tx/sender/sent.ts` and the sender ledger. The demo uses an experimental rig-specific profile with sealed C01 intrinsics. Camera–IMU extrinsics and timing acceptance (C02) remain **FAIL**. [Camera–IMU calibration](docs/DAY3C_C02.md)

## Other workflows

| Workflow | Entry points and instructions |
| --- | --- |
| Python XYZ demo and rollback | [Runbook](docs/EXPERIMENTAL_XYZ.md), [release evidence](reports/evidence/project16-demo/), UDP 5600/5611 |
| Hybrid runtime | [Build and deployment](docs/DAY2_RUNTIME.md), `python3 -m embedded_video_stabilizer.hybrid` |
| Roll-only demo | [Live](docs/DAY3B_LIVE.md), [offline and setup](docs/DAY3_ROLL.md) |
| Camera–IMU calibration | [C01 intrinsics](docs/DAY3C_C01.md), [C02 extrinsics and time offset](docs/DAY3C_C02.md) |
| Offline reference and tests | `./scripts/check_host.sh`, `./scripts/smoke_test_host.sh`, `./scripts/reproduce_day1.sh run-01` |
| Historical experiments | [Archive and file locations](archive/) |

`native/` also holds the shared IMU, GPU ABI and GLSL shader. `src/` holds the Python baseline, `configs/` the profiles, `tests/xyz/` the C++ parity and ID checks and `reports/` the engineering evidence. `data/`, `outputs/`, builds and downloaded assets are local. [Architecture](docs/ARCHITECTURE.md) · [Project progress](PROGRESS.md) · [Development](docs/DEVELOPMENT.md)
