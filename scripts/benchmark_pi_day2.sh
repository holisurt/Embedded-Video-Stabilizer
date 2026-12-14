#!/usr/bin/env bash
# Run Day 2 workloads serially to keep CPU, thermal and queue evidence comparable.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd -- "$root"
export PYTHONPATH="$root/src"
export PYTHONDONTWRITEBYTECODE=1
id=${1:-$(date -u +%Y%m%dT%H%M%SZ)}
duration=${2:-30}
if [[ ! "$id" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ || ! "$duration" =~ ^[1-9][0-9]*$ ]]; then
    printf 'Usage: %s RUN_ID SECONDS [360p|540p|720p]\n' "$0" >&2
    exit 2
fi
profiles=(360p 540p 720p)
if [[ $# -gt 2 ]]; then
    if [[ ! "$3" =~ ^(360p|540p|720p)$ ]]; then
        exit 2
    fi
    profiles=("$3")
fi
run_root="outputs/day2-$id"
if [[ -e "$run_root" || -e "data/day2-$id" ]]; then
    printf 'Choose a fresh run ID.\n' >&2
    exit 2
fi
mkdir -p "$run_root"
printf 'profile,workload,exit_code\n' > "$run_root/commands.csv"
failed=0
run() {
    local workload=$1 status
    shift
    if "$@" > "$run_root/$profile-$workload.log" 2>&1; then
        status=0
    else
        status=$?
        failed=1
    fi
    printf '%s,%s,%s\n' "$profile" "$workload" "$status" >> "$run_root/commands.csv"
}
for profile in "${profiles[@]}"; do
    dataset="data/day2-$id/$profile"
    sub="$run_root/$profile"
    mkdir -p "$sub"
    cmd=(python3 -m embedded_video_stabilizer.hybrid --profile "$profile")
    run fixture python3 -m embedded_video_stabilizer.offline --overlay "configs/$profile.toml" generate \
        "$dataset" --scenario shake --seconds "$duration"
    run camera "${cmd[@]}" run LIVE_BYPASS "$sub/camera" --sensors camera --seconds 5 --without-encoder
    run imu "${cmd[@]}" run LIVE_BYPASS "$sub/imu" --sensors imu --seconds 5 --without-encoder
    run equivalence "${cmd[@]}" equivalence "$sub/equivalence"
    run marker "${cmd[@]}" encoder-marker "$sub/marker"
    run cpu-reference "${cmd[@]}" run SYNTHETIC_REPLAY "$sub/cpu-reference" --dataset "$dataset" --cpu-reference
    run gpu-only "${cmd[@]}" run SYNTHETIC_REPLAY "$sub/gpu-only" --dataset "$dataset" --geometry-only --without-encoder
    run gpu-encode "${cmd[@]}" run SYNTHETIC_REPLAY "$sub/gpu-encode" --dataset "$dataset" --geometry-only
    run synthetic "${cmd[@]}" run SYNTHETIC_REPLAY "$sub/synthetic" --dataset "$dataset" --paced
    run synthetic-eval "${cmd[@]}" synthetic-check "$dataset" "$sub/synthetic"
    run concurrent "${cmd[@]}" run LIVE_BYPASS "$sub/concurrent" --seconds "$duration" --without-encoder
    run live-diagnostic "${cmd[@]}" run LIVE_DIAGNOSTIC_WARP "$sub/live-diagnostic" --seconds "$duration"
done
python3 scripts/summarize_pi_day2.py "$run_root"
printf 'Per-command exit codes: %s/commands.csv\n' "$run_root"
exit "$failed"
