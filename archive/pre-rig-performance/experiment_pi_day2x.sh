#!/usr/bin/env bash
# Paired 720p trials on the same synthetic dataset; neither candidate is implicit.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd -- "$root"
dataset=${1:?Pass the existing Pi five-second 720p synthetic dataset}
target=${2:?Pass a fresh ignored output directory}
mkdir -- "$target"
export PYTHONPATH="$root/src"
export PYTHONDONTWRITEBYTECODE=1
sdk="$root/outputs/sdk-download/root"
if ! pkg-config --exists egl glesv2; then
    export PKG_CONFIG_PATH="$sdk/usr/lib/aarch64-linux-gnu/pkgconfig"
    export PKG_CONFIG_SYSROOT_DIR="$sdk"
fi
cmake -S native -B build/day2-pbo -DCMAKE_BUILD_TYPE=Release -DEVS_PBO_EXPERIMENT=ON
cmake --build build/day2-pbo -j2
ctest --test-dir build/day2-pbo --output-on-failure
failed=0
printf 'trial,exit_code\n' > "$target/attempts.csv"
record() {
    local name=$1 code
    shift
    if "$@"; then
        code=0
    else
        code=$?
        failed=1
    fi
    printf '%s,%s\n' "$name" "$code" >> "$target/attempts.csv"
}
record pbo-ring python3 archive/pre-rig-performance/probe_day2x_readback.py build/day2-pbo/libevs_gpu.so "$target/pbo-ring.json"

run() {
    local library=$1 converter=$2 tag=$3
    shift 3
    record "$tag" env EVS_I420_BACKEND="$converter" python3 -m embedded_video_stabilizer.hybrid --profile 720p \
        --library "$library" run SYNTHETIC_REPLAY "$target/$tag" --dataset "$dataset" "$@"
}
direct=build/day2/libevs_gpu.so
pbo=build/day2-pbo/libevs_gpu.so
record pbo-equivalence python3 -m embedded_video_stabilizer.hybrid --profile 720p --library "$pbo" equivalence "$target/pbo-equivalence"
run "$direct" opencv direct-1 --geometry-only
run "$pbo" opencv pbo-1 --geometry-only
run "$pbo" opencv pbo-2 --geometry-only
run "$direct" opencv direct-2 --geometry-only
run "$direct" libyuv libyuv-1 --geometry-only
run "$direct" libyuv libyuv-2 --geometry-only
run "$direct" opencv direct-3 --geometry-only
record libyuv-marker env EVS_I420_BACKEND=libyuv python3 -m embedded_video_stabilizer.hybrid --profile 720p \
    encoder-marker "$target/libyuv-marker"
run "$direct" libyuv libyuv-synthetic --paced
record libyuv-synthetic-check python3 -m embedded_video_stabilizer.hybrid --profile 720p synthetic-check "$dataset" "$target/libyuv-synthetic"
for converter in opencv libyuv libyuv opencv; do
    trial="$target/live-$converter-$(date +%s)"
    record "${trial##*/}" env EVS_I420_BACKEND="$converter" python3 -m embedded_video_stabilizer.hybrid --profile 720p run \
        LIVE_DIAGNOSTIC_WARP "$trial" --seconds 8
done
exit "$failed"
