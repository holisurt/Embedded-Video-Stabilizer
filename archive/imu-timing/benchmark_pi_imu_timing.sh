#!/usr/bin/env bash
# Compare acquisition stages serially, preserving every command exit status.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
export PYTHONPATH=src EVS_IMU_TIMING=1 EVS_I420_BACKEND=libyuv
root=${1:?Use a fresh output directory}
seconds=${2:-20}
[[ "$seconds" =~ ^[1-9][0-9]*$ ]] && (( seconds <= 60 ))
mkdir -- "$root"
report="$root/commands.csv"
printf 'workload,profile,csv_mode,storage,seconds,exit\n' > "$report"

run() {
    local workload=$1 profile=$2 writer=$3 storage=$4 duration=$5 mode=$6 name destination temporary='' rc=0
    shift 6
    name="$workload-$profile-$writer"
    destination="$root/$name"
    if [[ "$storage" == tmpfs ]]; then
        temporary=$(mktemp -d /dev/shm/evs-imu-timing.XXXXXXXX)
        destination="$temporary/capture"
    fi
    EVS_IMU_CSV="$writer" python3 -m embedded_video_stabilizer.hybrid --profile "$profile" \
        run "$mode" "$destination" --seconds "$duration" "$@" > "$root/$name.log" 2>&1 || rc=$?
    if [[ -n "$temporary" ]]; then
        mkdir -- "$root/$name"
        if [[ -d "$destination" ]]; then
            find "$destination" -maxdepth 1 -type f \( -name '*.csv' -o -name '*.json' -o -name '*.log' \) \
                -exec cp -- {} "$root/$name/" \;
        fi
        # This mktemp directory holds only this run's disposable, local capture.
        rm -r -- "$temporary"
    fi
    printf '%s,%s,%s,%s,%s,%s\n' "$workload" "$profile" "$writer" "$storage" "$duration" "$rc" >> "$report"
}

run standalone 720p inline disk "$seconds" LIVE_BYPASS --sensors imu --without-encoder
run standalone 720p batch disk "$seconds" LIVE_BYPASS --sensors imu --without-encoder
for profile in 540p 720p; do
    run camera "$profile" inline disk "$seconds" LIVE_BYPASS --without-encoder
    run gpu "$profile" inline disk "$seconds" LIVE_DIAGNOSTIC_WARP --without-encoder
    run encode_ram "$profile" inline tmpfs "$seconds" LIVE_DIAGNOSTIC_WARP
    run full "$profile" inline disk "$seconds" LIVE_DIAGNOSTIC_WARP
    run full "$profile" batch disk "$seconds" LIVE_DIAGNOSTIC_WARP
done
# Reverse A/B ordering for a longer second comparison at the target resolution.
run paired 720p batch disk 60 LIVE_DIAGNOSTIC_WARP
run paired 720p inline disk 60 LIVE_DIAGNOSTIC_WARP
awk -F, 'NR > 1 && $6 != 0 { bad=1 } END { exit bad }' "$report"
