#!/bin/bash
set -eu
ROOT="$HOME/project16-exp"
SDK="$HOME/project16-day2/run.xvPF9ocr/outputs/sdk-download/root"
SRC="$HOME/project16-day3/experimental-xyz.pNSrKVqQ"
HERE="$(cd -- "$(dirname -- "$0")" && pwd)"
OUT="$ROOT/results/EXP05A/run_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT"
cp "$HERE"/exp05a.{cpp,py,sh} "$OUT/"
exec > >(tee "$OUT/summary.txt") 2>&1
echo "EXP05A | $(date -Is) | $OUT"
vcgencmd measure_temp; vcgencmd get_throttled
cd "$SRC"
PYTHONPATH=src:. PYTHONDONTWRITEBYTECODE=1 python3 "$OUT/exp05a.py" "$OUT" | tee "$OUT/cpu.jsonl"
g++ -O2 -Wall -Wextra -std=c++17 -I"$SDK/usr/include" "$OUT/exp05a.cpp" -L"$SDK/usr/lib/aarch64-linux-gnu" -lEGL -lGLESv2 -o "$OUT/probe"
echo 'case,exit_code' > "$OUT/cases.csv"
for mode in upload cma; do
 echo "========== GPU $mode =========="
 rc=0
 EGL_PLATFORM=surfaceless timeout 120s "$OUT/probe" 960 540 "$mode" 120 "$OUT/gpu_$mode.csv" "$OUT" > "$OUT/gpu_$mode.log" 2>&1 || rc=$?
 cat "$OUT/gpu_$mode.log"
 echo "$mode,$rc" >> "$OUT/cases.csv"
 sleep 2
done
vcgencmd measure_temp; vcgencmd get_throttled
cat "$OUT/cases.csv"
{ echo '# EXP05A: GPU rectification'; echo '540p C01, original fixed-point OpenCV maps and support mask. Two alternating synthetic inputs. CMA includes CPU fill/sync every frame. GPU times include explicit completion; no-readback times exclude readback only. Pixel parity checked on both inputs. C02 remains FAIL.'; echo '```'; cat "$OUT/cpu.jsonl" "$OUT/gpu_upload.log" "$OUT/gpu_cma.log" "$OUT/cases.csv"; echo '```'; } > "$OUT/EXP05A.md"
echo "Results: $OUT"
