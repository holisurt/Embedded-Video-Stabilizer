#!/usr/bin/env bash
set -euo pipefail
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
DEPLOY="$HOME/project16-xyz-cpp-crop-trial.qN3wlr"
BIN="$DEPLOY/dist/bin/xyz_stabilizer"
PROFILE="$DEPLOY/source/configs/xyz-demo.json"
C01="$DEPLOY/c01"
CAP="$HOME/project16-xyz-cpp/capture-v2-retry"
SDK="$HOME/project16-day2/run.xvPF9ocr/outputs/sdk-download/root"
BASE="$HOME/project16-exp/results/EXP05C0/run_20261221_120735/stabilized"
OUT="$HOME/project16-exp/results/EXP05C1/run_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT"
exec > >(tee "$OUT/summary.txt") 2>&1
printf 'EXP05C1 | %s | %s\n' "$(date -Is)" "$OUT"
cp "$HERE/exp05c1.cpp" "$HERE/exp05c1_verify.py" "$0" "$OUT/"
cat > "$OUT/EXP05C1.md" <<'EOF'
# EXP05C.1a - Output-boundary DMA-BUF validation

Use actual pre-encode BGRA of the pinned C++ stabilized replay, not synthetic patterns. Audit exact GPU identity output for 12 frames per arm; separate paced measurement of 840 frames per arm. Copy and direct both use an identity shader with byte swizzle BGRA to RGBA, BGR4 V4L2 input pairing from EXP04E.2, 2 Mbps target, same input sequence. Direct renders to imported CMA FBO, waits glFinish and queues FD. Copy reads pixels and copies to CMA. Reference uses original libyuv and FFmpeg. Original algorithm and deployment are untouched.

This is not integrated stabilization latency. Original warp still runs in the separate reference generation, with dump enabled, and is not timed for comparison. File read and GPU upload are extra staging costs. Capture timestamps and decoded per-plane differences are reported; no visible ID check or optical live quality verification. No physical display latency or claim of zero internal driver copies. Color thresholds are provisional engineering screens, not final acceptance. C02 remains FAIL.
EOF
printf '%s  %s\n' 118dabd189393fc15399d48f063dd420789218b69cc85c2b47d2c825731321c4 "$BIN" | sha256sum -c -
(cd "$C01"; printf '%s  SHA256SUMS\n' 08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
(cd "$CAP"; printf '%s  SHA256SUMS\n' 29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
sha256sum "$BIN" "$DEPLOY/dist/lib/libevs_gpu.so" "$PROFILE" "$C01/SHA256SUMS" "$CAP/SHA256SUMS" > "$OUT/provenance.sha256"
test -r "$BASE/frames.csv"
test -r "$BASE/profile.json"
cmp "$BASE/profile.json" "$PROFILE"
python3 -c 'import numpy'
if command -v fuser >/dev/null && fuser /dev/video11 >/dev/null 2>&1; then echo 'Encoder busy'; exit 1; fi
avail=$(df -Pk "$OUT" | awk 'NR==2{print $4}'); test "$avail" -gt 7000000 || { echo 'Need at least 7 GB free'; exit 1; }
vcgencmd measure_temp; vcgencmd get_throttled
g++ -O2 -Wall -Wextra -std=c++17 -pthread -I"$SDK/usr/include" "$OUT/exp05c1.cpp" -L"$SDK/usr/lib/aarch64-linux-gnu" -lEGL -lGLESv2 -o "$OUT/exp05c1"
echo '========== ORIGINAL REFERENCE (dump, NOT timing) =========='
EGL_PLATFORM=surfaceless timeout --signal=INT --kill-after=10s 180s "$BIN" replay --video "$CAP/raw.mp4" --frames "$CAP/frames.csv" --imu "$CAP/imu.csv" --capture "$CAP/capture.json" --profile "$PROFILE" --c01 "$C01" --layout stabilized --backend v3d --encoder hardware --i420 libyuv --pace realtime --dump yes --stamp no --output "$OUT/reference" > "$OUT/reference.log" 2>&1
cat "$OUT/reference.log"
python3 - "$BASE" "$OUT/reference" <<'PY'
import csv,sys,json
from pathlib import Path
a,b=map(Path,sys.argv[1:]); keys='frame_id sensor_ns observed_ns status reason phase output_index lookahead_sensor_ns lookahead_observed_ns valid_pixels qw qx qy qz sw sx sy sz h00 h01 h02 h10 h11 h12 h20 h21 h22'.split()
def rows(p):
    with (p/'frames.csv').open() as f:return [[r[k] for k in keys] for r in csv.DictReader(f)]
x,y=rows(a),rows(b); assert len(x)==len(y)==840 and x==y,'baseline lineage/pose/geometry/valid pixel count differs'
assert (b/'preencode.bgra').stat().st_size==840*960*540*4
assert (b/'valid.mask').stat().st_size==840*960*540
print('Reference lineage, pose, homography and valid-pixel counts: EXACT vs EXP05C0')
PY
printf 'case,encoder_rc\n' > "$OUT/cases.csv"
for mode in copy direct; do
  for phase in audit measure; do
    if [[ "$phase" == audit ]]; then n=12; pace=unpaced; name="audit_$mode"; else n=840; pace=paced; name="$mode"; fi
    mkdir "$OUT/$name"; echo "========== $name =========="
    rc=0
    EGL_PLATFORM=surfaceless timeout --signal=INT --kill-after=5s 150s "$OUT/exp05c1" 960 540 "$mode" "$n" "$OUT/$name/output.h264" "$OUT/reference/preencode.bgra" "$pace" "$phase" > "$OUT/$name/encoder.log" 2>&1 || rc=$?
    cat "$OUT/$name/encoder.log"; echo "$name,$rc" >> "$OUT/cases.csv"
    if [[ "$rc" != 0 ]]; then echo "Stopped: $name failed. Results: $OUT"; exit "$rc"; fi
    vcgencmd measure_temp; vcgencmd get_throttled
  done
done
rc=0; python3 "$OUT/exp05c1_verify.py" "$OUT" || rc=$?
printf '\n## Verification\n\nExit code: %s (0 PASS, 2 REVIEW, 1 FAIL). See verification.json and per-arm logs.\n' "$rc" >> "$OUT/EXP05C1.md"
cat "$OUT/cases.csv"; echo "Results: $OUT"; exit "$rc"
