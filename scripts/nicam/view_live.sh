#!/usr/bin/env bash
# Run on the Ubuntu laptop before starting the Pi sender.
set -euo pipefail
PORT=${NICAM_PORT:-5610}
command -v ffplay >/dev/null || { echo 'ffplay is required' >&2; exit 1; }
exec ffplay -hide_banner -loglevel warning -fflags nobuffer -flags low_delay \
    -framedrop -sync video -probesize 32768 -analyzeduration 100000 -f mpegts \
    -x 1280 -y 360 "udp://0.0.0.0:$PORT?fifo_size=1024&overrun_nonfatal=1"
