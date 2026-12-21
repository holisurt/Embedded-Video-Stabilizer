#!/usr/bin/env bash
# Deploy the reviewed commit to a new directory on a trusted Raspberry Pi.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd -- "$root"
endpoint=${1:-pi@raspberrypi.local}
build_flag=${2:-}
if [[ -n "$build_flag" && "$build_flag" != "--local-sdk" ]]; then
    printf 'Usage: %s [user@host] [--local-sdk]\n' "$0" >&2
    exit 2
fi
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
paths=(scripts configs src tests native model/systemc outputs/.gitkeep data/.gitkeep pyproject.toml
       archive/pre-rig-performance archive/imu-timing)
git archive --format=tar "$revision" "${paths[@]}" | "${connector[@]}" "
    set -e
    cd '$remote'
    tar -xf -
    mkdir -p outputs
    printf '%s\n' '$revision' > outputs/source-revision.txt
    ./scripts/check_pi.sh > outputs/pi-inventory.txt
    python3 -c 'import numpy, cv2, picamera2, libcamera, smbus2'
    PYTHONPATH=src python3 -m unittest discover -v -s tests/unit
    PYTHONPATH=src python3 -m unittest discover -v -s tests/integration
    PYTHONPATH=src python3 -m unittest discover -v -s archive/pre-rig-performance
    ./scripts/build_pi_day2.sh '$build_flag'
"
printf 'Deployment directory: %s\n' "$remote"
