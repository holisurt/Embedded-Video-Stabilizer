#!/usr/bin/env bash
# Deploy the reviewed commit to a new directory on a trusted Raspberry Pi.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd -- "$root"
endpoint=${1:-pi@raspberrypi.local}
if [[ ! "$endpoint" =~ ^[a-zA-Z0-9_-]+@[a-zA-Z0-9.-]+$ ]]; then
    printf 'Pass a confirmed SSH endpoint in user@hostname or user@IPv4 form.\n' >&2
    exit 2
fi
if [[ -n $(git status --porcelain) ]]; then
    printf 'Review and commit the intended source before deploying the archive.\n' >&2
    exit 2
fi
connector=(ssh -F /dev/null -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=6 "$endpoint")
revision=$(git rev-parse HEAD)
device=$("${connector[@]}" 'tr -d "\000" </proc/device-tree/model')
if [[ "$device" != "Raspberry Pi 4 Model B"* ]]; then
    printf 'Unexpected device model: %s\n' "$device" >&2
    exit 2
fi
remote=$("${connector[@]}" 'base="$HOME/project16-day2"; mkdir -p "$base" && mktemp -d "$base/run.XXXXXXXX"')
if [[ ! "$remote" =~ ^/[a-zA-Z0-9_./-]+/project16-day2/run\.[a-zA-Z0-9]+$ ]]; then
    printf 'Unexpected deployment path.\n' >&2
    exit 2
fi
printf 'Deploy %s to %s:%s\n' "$revision" "$endpoint" "$remote"
git archive --format=tar "$revision" scripts configs src tests native outputs/.gitkeep data/.gitkeep pyproject.toml | "${connector[@]}" "
    set -e
    cd '$remote'
    tar -xf -
    mkdir -p outputs
    printf '%s\n' '$revision' > outputs/source-revision.txt
    ./scripts/check_pi.sh > outputs/pi-inventory.txt
    python3 -c 'import numpy, cv2, picamera2, libcamera, smbus2'
    PYTHONPATH=src python3 -m unittest discover -v -s tests/unit
    PYTHONPATH=src python3 -m unittest discover -v -s tests/integration
    if ! pkg-config --modversion egl glesv2; then
        printf 'BLOCKED: EGL/GLES development files required for native build. Source and Python tests deployed.\n'
        exit 2
    fi
    cmake -S native -B build/day2 -DCMAKE_BUILD_TYPE=Release
    cmake --build build/day2 -j2
    ctest --test-dir build/day2 --output-on-failure
    PYTHONPATH=src EVS_NATIVE_LIBRARY=build/day2/libevs_gpu.so EVS_REQUIRE_V3D=1 python3 -m unittest discover -v -s tests/integration
"
printf 'Deployment directory: %s\n' "$remote"
