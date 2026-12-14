#!/usr/bin/env bash
# Build on an ARM64 Pi with the installed stack, or with an explicitly requested local SDK.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd -- "$root"
sdk_flag=${1:-}
if [[ -n "$sdk_flag" && "$sdk_flag" != "--local-sdk" ]]; then
    printf 'Usage: %s [--local-sdk]\n' "$0" >&2
    exit 2
fi
if [[ "$sdk_flag" == "--local-sdk" ]] && ! pkg-config --exists egl glesv2; then
    if [[ $(uname -m) != aarch64 ]]; then
        printf 'The local SDK workflow expects Raspberry Pi OS ARM64.\n' >&2
        exit 2
    fi
    sdk_root="$root/outputs/sdk-download"
    mkdir -p "$sdk_root"
    (
        cd -- "$sdk_root"
        if ! test -r root/usr/include/KHR/khrplatform.h || ! test -r root/usr/include/EGL/egl.h || \
                ! test -r root/usr/include/GLES3/gl3.h; then
            apt-get download libegl-dev libgles-dev libgl-dev
            for pattern in libegl-dev libgles-dev libgl-dev; do
                packages=("$pattern"_*.deb)
                if [[ ${#packages[@]} -ne 1 || ! -f "${packages[0]}" ]]; then
                    printf 'Expected exactly one SDK archive for %s.\n' "$pattern" >&2
                    exit 1
                fi
                dpkg-deb -x "${packages[0]}" root
            done
        fi
        library_dir=root/usr/lib/aarch64-linux-gnu
        for soname in libEGL.so.1 libGLESv2.so.2; do
            runtime="/usr/lib/aarch64-linux-gnu/$soname"
            test -r "$runtime"
            if [[ ! -e "$library_dir/$soname" ]]; then
                ln -s "$runtime" "$library_dir/$soname"
            fi
        done
    )
    export PKG_CONFIG_PATH="$sdk_root/root/usr/lib/aarch64-linux-gnu/pkgconfig"
    export PKG_CONFIG_SYSROOT_DIR="$sdk_root/root"
fi
if ! pkg-config --modversion egl glesv2; then
    printf 'BLOCKED: EGL/GLES development files are unavailable. Use --local-sdk with operator approval.\n' >&2
    exit 2
fi
cmake -S native -B build/day2 -DCMAKE_BUILD_TYPE=Release
cmake --build build/day2 -j2
ctest --test-dir build/day2 --output-on-failure
PYTHONPATH=src EVS_NATIVE_LIBRARY=build/day2/libevs_gpu.so EVS_REQUIRE_V3D=1 \
    python3 -m unittest discover -v -s tests/integration
