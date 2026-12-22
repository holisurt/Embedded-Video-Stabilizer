#!/usr/bin/env bash
set -euo pipefail
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
BASE=${PRE_B2B:-"$HOME/project16-exp/results/EXP05C1B2B/run_20261221_152847_xrQ6ZG"}
REG=${PRE_B3:-"$HOME/project16-exp/results/EXP05C1B3/run_20261221_155927_ycjnenw0"}
DEPLOY="$HOME/project16-xyz-cpp-crop-trial.qN3wlr"
PROFILE="$DEPLOY/source/configs/xyz-demo.json"; C01="$DEPLOY/c01"; CAP="$HOME/project16-xyz-cpp/capture-v2-retry"
mkdir -p "$HOME/project16-exp/results/EXP05C2A"
OUT=$(mktemp -d "$HOME/project16-exp/results/EXP05C2A/run_$(date +%Y%m%d_%H%M%S)_XXXXXX")
exec > >(tee "$OUT/summary.txt") 2>&1
trap 'rc=$?; echo "Exit: $rc | Results: $OUT"' EXIT
echo "EXP05C2A | $(date -Is) | $OUT"
cp "$HERE"/{probe.cpp,prepare.py,verify.py,exp05c2a.sh,README.md} "$OUT/"
python3 - "$BASE" "$REG" <<'PY'
import sys,json
from pathlib import Path
for p in map(Path,sys.argv[1:]):assert json.loads((p/'verification.json').read_text())['status']=='PASS',p
print('B2B and B3 verification PASS')
PY
sha256sum --strict -c "$BASE/provenance.sha256" > "$OUT/b2b_provenance_check.log" || { cat "$OUT/b2b_provenance_check.log"; exit 1; }
(cd "$C01"; printf '%s  SHA256SUMS\n' 08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
(cd "$CAP"; printf '%s  SHA256SUMS\n' 29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
cmp "$PROFILE" "$BASE/direct_audit/profile.json"
for cmd in g++ gcc ffmpeg ffprobe timeout python3; do command -v "$cmd"; done
SDK=${SDK:-$(sed -n 's/^XYZ_OPENCV_SDK:PATH=//p' "$BASE/build/CMakeCache.txt" | head -1)}
SDK=${SDK:-$HOME/project16-xyz-cpp/sdk/root}; arch=$(gcc -print-multiarch)
test -d "$SDK/usr/include/opencv4"; echo "SDK=$SDK"
python3 "$OUT/prepare.py" "$BASE/source/native/xyz/render.cpp" "$C01" "$CAP" "$PROFILE" "$OUT"
g++ -std=c++17 -O2 -Wall -Wextra -I"$SDK/usr/include" -isystem "$SDK/usr/include/opencv4" -isystem "$SDK/usr/include/$arch/opencv4" "$OUT/probe.cpp" -L"$SDK/usr/lib/$arch" -Wl,-rpath-link,"$SDK/usr/lib/$arch" -lopencv_calib3d -lopencv_imgproc -lopencv_core -lEGL -lGLESv2 -o "$OUT/probe" > "$OUT/build.log" 2>&1 || { cat "$OUT/build.log"; exit 1; }
sha256sum "$OUT"/{probe,probe.cpp,original_rectifier.inc,calibration.txt,prepare.py,verify.py,exp05c2a.sh} "$BASE/source/native/xyz/render.cpp" "$BASE/dist/bin/xyz_stabilizer" "$PROFILE" "$C01/intrinsics.json" "$CAP/raw.mp4" > "$OUT/provenance.sha256"
ffprobe -v error -select_streams v:0 -show_entries stream=width,height,avg_frame_rate -of csv=p=0 "$CAP/raw.mp4" | tee "$OUT/probe_video.csv"
grep -qx '960,540,30/1' "$OUT/probe_video.csv"
{ vcgencmd measure_temp; vcgencmd get_throttled; } | tee "$OUT/thermal.txt"
# Exactly the B2B replay decoder pixel format and thread counts. Stream, do not dump full raw input.
timeout 600s ffmpeg -nostdin -hide_banner -loglevel error -xerror -threads 2 -i "$CAP/raw.mp4" -map 0:v:0 -an -fps_mode passthrough -filter_threads 2 -threads 2 -f rawvideo -pix_fmt bgra pipe:1 2> "$OUT/decoder.log" | EGL_PLATFORM=surfaceless timeout 600s "$OUT/probe" "$OUT/calibration.txt" 840 "$OUT" | tee "$OUT/probe.log"
{ vcgencmd measure_temp; vcgencmd get_throttled; } | tee -a "$OUT/thermal.txt"
python3 "$OUT/verify.py" "$OUT"
