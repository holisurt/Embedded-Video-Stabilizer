#!/usr/bin/env bash
# Inventory required local tools without printing the environment or credentials.
set -uo pipefail

probe() {
    local label=$1
    shift
    local output status
    output=$("$@" 2>&1)
    status=$?
    if ((status == 0)); then
        printf 'PASS %s (exit 0)\n%s\n' "$label" "$output"
    else
        printf 'FAIL %s (exit %s)\n%s\n' "$label" "$status" "$output"
        failed=1
    fi
}

failed=0
probe "Operating system" sed -n 's/^PRETTY_NAME=//p' /etc/os-release
probe "Architecture" uname -m
probe "Python" python3 --version
probe "NumPy and OpenCV imports" python3 -c 'import numpy, cv2; print(f"NumPy {numpy.__version__}, OpenCV {cv2.__version__}")'
probe "Git" git --version
probe "GCC" bash -o pipefail -c 'gcc --version | sed -n "1p"'
probe "G++" bash -o pipefail -c 'g++ --version | sed -n "1p"'
probe "CMake" bash -o pipefail -c 'cmake --version | sed -n "1p"'
probe "FFmpeg" bash -o pipefail -c 'ffmpeg -version | sed -n "1p"'
probe "SystemC (pkg-config)" pkg-config --modversion systemc
probe "Codex CLI" codex --version
probe "Root and workspace free storage" df -h / .
probe "Host memory" free -h
exit "$failed"
