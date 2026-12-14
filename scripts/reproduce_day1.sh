#!/usr/bin/env bash
# Generate, stabilize and evaluate every Day 1 synthetic workload.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd -- "$root"
export PYTHONPATH="$root/src"
export PYTHONDONTWRITEBYTECODE=1
run_id=${1:-$(date -u +%Y%m%dT%H%M%SZ)}
if [[ ! "$run_id" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]]; then
    printf 'Run ID must start with a letter or digit and contain only letters, digits, dots, hyphens or underscores.\n' >&2
    exit 2
fi
for scenario in stationary shake deliberate; do
    dataset="data/day1-${run_id}/${scenario}"
    output="outputs/day1-${run_id}/${scenario}"
    python3 -m embedded_video_stabilizer.offline --overlay configs/offline.toml generate "$dataset" --scenario "$scenario"
    python3 -m embedded_video_stabilizer.offline --overlay configs/offline.toml stabilize "$dataset" "$output"
    python3 -m embedded_video_stabilizer.offline evaluate "$dataset" "$output" --check
done
