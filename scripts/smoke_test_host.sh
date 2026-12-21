#!/usr/bin/env bash
# Run the host-only Python and SystemC baseline from any working directory.
set -uo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd) || exit 1
cd -- "$root" || exit 1
export PYTHONPATH="$root/src"
export PYTHONDONTWRITEBYTECODE=1
failed=0

run() {
    local label=$1 status
    shift
    printf '\n%s\n' "$label"
    "$@"
    status=$?
    if ((status == 0)); then
        printf 'PASS %s (exit 0)\n' "$label"
    else
        printf 'FAIL %s (exit %s)\n' "$label" "$status"
        failed=1
    fi
    return "$status"
}

run "Configuration and calibration tests" python3 -m unittest discover -v -s tests/unit
run "Host package and synthetic OpenCV warp tests" python3 -m unittest discover -v -s tests/integration

run "Pre-rig endurance watchdog tests" python3 -m unittest discover -v -s archive/pre-rig-performance

simulate() (
    set -e
    local_build_parent="$root/outputs/host-smoke"
    mkdir -p "$local_build_parent"
    build_dir=$(mktemp -d "$local_build_parent/run.XXXXXX")
    flags=$(pkg-config --cflags --libs systemc)
    read -r -a systemc_flags <<< "$flags"
    printf 'Compile (C++17): %s %s\n' "${CXX:-g++}" "$flags"
    "${CXX:-g++}" -std=c++17 -Wall -Wextra -Wpedantic \
        model/systemc/camera_timing.cpp -o "$build_dir/camera_timing" "${systemc_flags[@]}"
    printf 'Run: %s\n' "${build_dir#"$root/"}"/camera_timing
    "$build_dir/camera_timing"
)
run "SystemC five-frame simulation" simulate
exit "$failed"
