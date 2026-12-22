#!/usr/bin/env bash
set -euo pipefail
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
exec python3 "$HERE/exp05c1b3.py" "$@"
