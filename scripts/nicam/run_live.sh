#!/usr/bin/env bash
# Run the verified DEMO04 paired path. Arguments: lookahead (5|8|15), seconds.
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "$0")/../.." && pwd)
L=${1:-8}
SECONDS_TO_RUN=${2:-30}
PI_IP=${NICAM_PI_IP:-10.42.0.2}
LAPTOP_IP=${NICAM_LAPTOP_IP:-10.42.0.1}
PORT=${NICAM_PORT:-5610}
ARM=${NICAM_ARM:-direct}
C01=$(realpath -m -- "${NICAM_C01:-$HOME/project16-xyz-cpp-crop-trial.qN3wlr/c01}")
DIST="$ROOT/dist/nicam-live"
BIN="$DIST/bin/xyz_stabilizer"
case "$L" in 5|8|15) ;; *) echo "lookahead must be 5, 8 or 15" >&2; exit 2;; esac
case "$ARM" in direct) flag=1;; copy) flag=0;; *) echo "NICAM_ARM must be direct or copy" >&2; exit 2;; esac
python3 - "$SECONDS_TO_RUN" "$PI_IP" "$LAPTOP_IP" "$PORT" <<'PY'
import ipaddress,sys
seconds,src,dst,port=sys.argv[1:]
assert seconds.isdecimal() and 1<=int(seconds)<=120, "seconds must be 1..120"
assert port.isdecimal() and 1024<=int(port)<=65535, "port must be 1024..65535"
ipaddress.IPv4Address(src); ipaddress.IPv4Address(dst)
PY
test -x "$BIN" || { echo 'Run scripts/nicam/build_pi.sh first.' >&2; exit 1; }
(cd "$DIST"; sha256sum --strict -c runtime.sha256)
(cd "$C01"; printf '%s  SHA256SUMS\n' 08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
for dev in /dev/video11 /dev/dma_heap/linux,cma; do
    test -r "$dev" && test -w "$dev" || { echo "Cannot access $dev" >&2; exit 1; }
done
if command -v fuser >/dev/null && fuser /dev/video11 >/dev/null 2>&1; then
    echo 'Encoder is busy; stop the old demo first.' >&2; exit 1
fi
ffmpeg -hide_banner -bsfs | grep -x setts >/dev/null || { echo 'Missing FFmpeg setts bitstream filter' >&2; exit 1; }
OUT=${NICAM_OUTPUT:-$HOME/project16-exp/results/NICAM_LIVE_READY}
mkdir -p "$OUT"
RUN=$(mktemp -d "$OUT/L$L-$ARM.XXXXXX")
python3 - "$ROOT/configs/xyz-demo.json" "$RUN/profile.json" "$L" <<'PY'
import json,sys
with open(sys.argv[1]) as f: p=json.load(f)
assert p["c02_validation"]=="FAIL" and p["lookahead"]==15 and p["fps"]==30 and p["image_size"]==[960,540]
p["lookahead"]=int(sys.argv[3])
with open(sys.argv[2],"x") as f: json.dump(p,f,indent=2);f.write("\n")
PY
sha256sum "$ROOT/configs/xyz-demo.json" "$RUN/profile.json" "$BIN" > "$RUN/inputs.sha256"
if [[ -d "$ROOT/.git" ]]; then git -C "$ROOT" rev-parse HEAD > "$RUN/source-revision.txt"; fi
echo "Output: $RUN"
echo "RAW left | STABILIZED right | $ARM | L$L | C02 FAIL (experimental)"
echo "Keep the rig STILL during startup gyro bias; move only after CAMERA_STARTED."
EVS_EXP05C1B1=1 EVS_EXP05C1B2B="$flag" EVS_NICAM_AUDIT=0 EGL_PLATFORM=surfaceless \
    "$BIN" send --profile "$RUN/profile.json" --c01 "$C01" --seconds "$SECONDS_TO_RUN" \
    --layout paired --stamp no --dump no --backend v3d --encoder hardware --i420 libyuv \
    --source-ip "$PI_IP" --destination-ip "$LAPTOP_IP" --port "$PORT" --output "$RUN/sender" \
    2>&1 | tee "$RUN/runtime.log"
echo "Saved sender video, encoder/camera/IMU/frame ledgers, metrics: $RUN/sender"
