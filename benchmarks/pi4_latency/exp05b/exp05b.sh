#!/bin/bash
set -euo pipefail
ROOT="$HOME/project16-exp"
SDK="$HOME/project16-day2/run.xvPF9ocr/outputs/sdk-download/root"
SRC="$HOME/project16-day3/experimental-xyz.pNSrKVqQ"
HERE="$(cd -- "$(dirname -- "$0")" && pwd)"
OUT="$ROOT/results/EXP05B/run_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT"
cp "$HERE"/exp05b.{cpp,py,sh} "$OUT/"
exec > >(tee "$OUT/summary.txt") 2>&1
echo "EXP05B | $(date -Is) | $OUT"
vcgencmd measure_temp; vcgencmd get_throttled
cd "$SRC"
PYTHONPATH=src:. PYTHONDONTWRITEBYTECODE=1 python3 "$OUT/exp05b.py" prepare "$OUT" | tee "$OUT/prepare.log"
g++ -O2 -Wall -Wextra -std=c++17 -I"$SDK/usr/include" "$OUT/exp05b.cpp" -L"$SDK/usr/lib/aarch64-linux-gnu" -lEGL -lGLESv2 -o "$OUT/probe"
echo 'case,exit_code' > "$OUT/cases.csv"
for mode in baseline two fused; do
 echo "========== $mode =========="
 rc=0
 EGL_PLATFORM=surfaceless timeout 120s "$OUT/probe" 960 540 "$mode" 120 "$OUT/$mode.csv" "$OUT" > "$OUT/$mode.log" 2>&1 || rc=$?
 cat "$OUT/$mode.log"
 echo "$mode,$rc" >> "$OUT/cases.csv"
 sleep 2
done
rc=0
python3 "$OUT/exp05b.py" verify "$OUT" > "$OUT/verification.log" 2>&1 || rc=$?
cat "$OUT/verification.log"
echo "verification,$rc" >> "$OUT/cases.csv"
vcgencmd measure_temp; vcgencmd get_throttled
cat "$OUT/cases.csv"
{ echo '# EXP05B: fused GPU rectification and warp'; echo '540p C01, C02 remains FAIL. Six synthetic homographies and two images. Baseline CPU2 rectification plus separately timed CMA GPU warp is a staged estimate, not live integration. Two-pass and fused timing runs omit readback; validation runs separately. Fused uses map composition and one image interpolation, not pixel-identical to two-pass. Provisional parity gates: MAE <=0.15, alpha-mask disagreement <=0.001, invalid nonzero channel fraction <=0.001. No real camera, IMU, encoder or landmark measurement.'; echo '```'; cat "$OUT/prepare.log" "$OUT/baseline.log" "$OUT/two.log" "$OUT/fused.log" "$OUT/verification.log" "$OUT/cases.csv"; echo '```'; } > "$OUT/EXP05B.md"
echo "Results: $OUT"
exit "$rc"
