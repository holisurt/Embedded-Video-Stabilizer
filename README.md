# Project 16 · Embedded Video Stabilizer

Project 16 stabilizes handheld video on three axes using a camera and gyroscope. The C++ XYZ runtime in `native/xyz/` provides replay and UDP receive on Linux, plus live capture on Raspberry Pi 4.

## Clone and build

```bash
git clone https://github.com/holisurt/Embedded-Video-Stabilizer.git
cd Embedded-Video-Stabilizer
```

The default checkout follows `main`. Use tag `cpp-xyz-paired-crop` at `68e71d3` to reproduce the published paired crop revision before cleanup.

On Debian-family Linux, install the host build and playback dependencies:

```bash
sudo apt-get install build-essential cmake pkg-config git curl ffmpeg \
  libopencv-dev libjson-c-dev libssl-dev libegl-dev libgles-dev
```

Build from the checkout root. The install puts `xyz_stabilizer` in `$art/dist-host/bin/`. [Local SDK alternative](docs/XYZ_CPP_RUNTIME.md#build)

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

## Get C01 and replay

Download `experimental-xyz-bounded.tar` from the public `project16-demo-20261218` release. Verify the TAR, extract `c01/validation`, and verify the C01 manifest and its five payloads. [Download and checksum commands](docs/XYZ_CPP_RUNTIME.md#prepare-the-release-inputs)

Obtain `capture-v2-retry.tar.gz` directly from the project operator. The runbook gives its SHA-256, the layout after unpacking, the 11-payload manifest check and the exact replay commands. Use `--layout paired` for side-by-side 1920×540 or `--layout stabilized` for a single 960×540 panel. Each run emits `stabilized.mp4` and `frames.csv`. [Capture handoff](docs/XYZ_CPP_RUNTIME.md#unpack-the-replay-capture) · [Replay commands](docs/XYZ_CPP_RUNTIME.md#replay-parity-and-benchmark)

## Run live on Raspberry Pi 4

Build the camera-enabled sender on the Pi with `XYZ_WITH_CAMERA=ON` and copy the verified C01 bundle. Start the laptop receiver, then open FFplay, then start the Pi sender. The C++ receiver accepts MPEG-TS on **UDP 5610**, saves it as `<receiver-output>/received.ts` and forwards preview to FFplay on **loopback UDP 5611**. Select paired or stabilized on the sender. The demo profile is experimental. Published C++ results cover sealed replay and stationary Pi trials. [Pi build](docs/XYZ_CPP_RUNTIME.md#build-on-raspberry-pi-4) · [Receiver, FFplay and sender commands](docs/XYZ_CPP_RUNTIME.md#live-receiver-and-sender)
