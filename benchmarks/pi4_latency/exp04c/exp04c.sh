#!/bin/bash
set -eu
ROOT="$HOME/project16-exp"
SDK="$HOME/project16-day2/run.xvPF9ocr/outputs/sdk-download/root"
HERE="$(cd -- "$(dirname -- "$0")" && pwd)"
WORK="$ROOT/workspace/EXP04C"
OUT="$ROOT/results/EXP04C/run_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$WORK" "$OUT"
cp "$HERE/exp04c.cpp" "$WORK/exp04c.cpp"
cp "$HERE/exp04c.cpp" "$HERE/exp04c.sh" "$OUT/"
exec > >(tee "$OUT/summary.txt") 2>&1
printf 'EXP04C | %s\nResults: %s\n' "$(date -Is)" "$OUT"
vcgencmd measure_temp; vcgencmd get_throttled
g++ -O2 -Wall -Wextra -std=c++17 -I"$SDK/usr/include" "$WORK/exp04c.cpp" -L"$SDK/usr/lib/aarch64-linux-gnu" -lEGL -lGLESv2 -o "$WORK/probe"
ldd "$WORK/probe"
printf 'case,width,height,mode,exit_code\n' > "$OUT/cases.csv"
i=0
for geometry in '960 540' '1280 720'; do
  read -r w h <<< "$geometry"
  for mode in upload system cma; do
    i=$((i+1)); name="C${i}_${w}x${h}_${mode}"
    echo "========== $name =========="
    rc=0
    EGL_PLATFORM=surfaceless timeout 90s "$WORK/probe" "$w" "$h" "$mode" 120 "$OUT/$name.csv" > "$OUT/$name.log" 2>&1 || rc=$?
    cat "$OUT/$name.log"
    echo "$name,$w,$h,$mode,$rc" >> "$OUT/cases.csv"
    sleep 2
  done
done
vcgencmd measure_temp; vcgencmd get_throttled
cat "$OUT/cases.csv"
echo "Results: $OUT"
