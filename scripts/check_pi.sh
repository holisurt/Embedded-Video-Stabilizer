#!/usr/bin/env bash
# Read-only inventory for a locally connected bookworm-or-newer Pi environment.
set -uo pipefail

model_file=/proc/device-tree/model
if [[ ! -r "$model_file" ]]; then
    printf 'SKIPPED Pi inventory (no readable device-tree board model)\n'
    exit 0
fi
model=$(tr -d '\000' < "$model_file")
case "$model" in
    "Raspberry Pi 4 Model B"*|"Raspberry Pi 5 Model B"*) ;;
    *)
        printf 'SKIPPED Pi inventory (unsupported board: %s)\n' "$model"
        exit 0
        ;;
esac

probe() {
    local label=$1 tool=$2 status
    shift 2
    if ! command -v "$tool" >/dev/null; then
        printf 'UNVERIFIED %s (%s unavailable)\n' "$label" "$tool"
        return
    fi
    printf '\n%s\n' "$label"
    "$tool" "$@"
    status=$?
    printf '%s command exit %s\n' "$label" "$status"
}

show_nodes() {
    local label=$1
    shift
    if (($#)); then
        printf '%s nodes: %s\n' "$label" "$*"
    else
        printf 'UNVERIFIED %s (no device nodes found)\n' "$label"
    fi
}

printf 'Board model: %s\n' "$model"
probe "OS" sed -n 's/^PRETTY_NAME=//p' /etc/os-release
probe "Architecture" uname -m
probe "CPU" lscpu
probe "RAM" free -h
probe "Storage" df -h /
probe "Temperature" vcgencmd measure_temp
probe "Throttling flags" vcgencmd get_throttled
if command -v rpicam-hello >/dev/null; then
    probe "Camera inventory" timeout 15 rpicam-hello --list-cameras
elif command -v libcamera-hello >/dev/null; then
    probe "Camera inventory" timeout 15 libcamera-hello --list-cameras
else
    printf 'UNVERIFIED camera (rpicam-hello and libcamera-hello unavailable)\n'
fi
shopt -s nullglob
show_nodes "V4L2" /dev/video[0-9]* /dev/media[0-9]*
show_nodes "DRM" /dev/dri/card* /dev/dri/renderD*
show_nodes "I2C" /dev/i2c-*
show_nodes "SPI" /dev/spidev*
probe "V4L2 device inventory" v4l2-ctl --list-devices
if command -v eglinfo >/dev/null; then
    probe "EGL capability" timeout 15 eglinfo -B
else
    printf 'UNVERIFIED EGL (eglinfo unavailable)\n'
fi
printf '\nInventory only. Review device detection, throttle flags and renderer before assigning PASS.\n'
