#!/usr/bin/env bash
# Build the existing Day 2 native backend using installed headers or an extracted Pi SDK.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd -- "$root"

if [[ $# -ne 0 && ( $# -ne 2 || $1 != --sdk-root ) ]]; then
    printf 'BLOCKED Usage: %s [--sdk-root /path/to/extracted/sdk/root]\n' "$0" >&2
    exit 2
fi
if [[ $(uname -m) != aarch64 ]]; then
    printf 'BLOCKED This build helper is for the ARM64 Pi. Use native CMake directly on the host.\n' >&2
    exit 2
fi
if [[ $# -eq 2 ]]; then
    sdk=$2
    if [[ ! -d "$sdk" || ! -r "$sdk/usr/include/EGL/egl.h" || ! -r "$sdk/usr/include/GLES3/gl3.h" ]]; then
        printf 'BLOCKED Extracted EGL/GLES SDK is incomplete or unavailable: %s\n' "$sdk" >&2
        exit 2
    fi
    sdk=$(cd -- "$sdk" && pwd)
    export PKG_CONFIG_PATH="$sdk/usr/lib/aarch64-linux-gnu/pkgconfig"
    export PKG_CONFIG_LIBDIR="$PKG_CONFIG_PATH"
    export PKG_CONFIG_SYSROOT_DIR="$sdk"
fi
if ! pkg-config --modversion egl glesv2; then
    printf 'BLOCKED EGL/GLES development files are unavailable. Supply the verified Day 2 SDK with --sdk-root.\n' >&2
    exit 2
fi
cmake -S native -B build/day3b -DCMAKE_BUILD_TYPE=Release -DEVS_TEST_SHADER_FAILURE=ON
cmake --build build/day3b -j2
EGL_PLATFORM=surfaceless ctest --test-dir build/day3b --output-on-failure
printf 'PASS Native library: %s/build/day3b/libevs_gpu.so\n' "$root"
printf 'PASS Native IMU library: %s/build/day3b/libevs_imu.so\n' "$root"
