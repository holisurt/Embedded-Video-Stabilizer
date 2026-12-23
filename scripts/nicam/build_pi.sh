#!/usr/bin/env bash
# Build on the Raspberry Pi; no system packages are installed here.
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "$0")/../.." && pwd)
SDK=$(realpath -m -- "${NICAM_SDK:-$HOME/project16-xyz-cpp/sdk/root}")
BUILD="$ROOT/build/nicam-live"
DIST="$ROOT/dist/nicam-live"
for cmd in cmake ctest g++ gcc pkg-config ffmpeg ffprobe python3 sha256sum; do
    command -v "$cmd" >/dev/null || { echo "Missing $cmd" >&2; exit 1; }
done
test -d "$SDK/usr/include/opencv4" || {
    echo "Missing compatible SDK at $SDK. Set NICAM_SDK to the existing SDK root, or use scripts/prepare_xyz_sdk.sh pi NEW_DIRECTORY." >&2
    exit 1
}
if [[ -d "$ROOT/.git" ]]; then
    bash "$ROOT/scripts/nicam/verify_source.sh"
else
    echo 'Source provenance check skipped: use a full git clone to verify the patch chain.'
fi
export PKG_CONFIG_PATH="$SDK/usr/lib/$(gcc -print-multiarch)/pkgconfig"
export PKG_CONFIG_SYSROOT_DIR="$SDK"
cmake -S "$ROOT/native" -B "$BUILD" \
    -DCMAKE_BUILD_TYPE=Release -DEVS_BUILD_XYZ=ON -DXYZ_WITH_CAMERA=ON \
    -DXYZ_OPENCV_SDK="$SDK" -DEVS_TEST_SHADER_FAILURE=ON -DBUILD_TESTING=ON \
    -DEVS_PBO_EXPERIMENT=OFF -DEVS_SANITIZE=OFF
cmake --build "$BUILD" -j"${NICAM_JOBS:-3}"
EGL_PLATFORM=surfaceless ctest --test-dir "$BUILD" --output-on-failure
cmake --install "$BUILD" --prefix "$DIST"
(cd "$DIST"; sha256sum bin/xyz_stabilizer lib/libevs_gpu.so lib/libevs_imu.so > runtime.sha256)
echo "BUILD PASS: $DIST/bin/xyz_stabilizer"
