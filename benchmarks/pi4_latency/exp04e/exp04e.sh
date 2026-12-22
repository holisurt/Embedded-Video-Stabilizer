#!/bin/bash
set -euo pipefail
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
SDK="$HOME/project16-day2/run.xvPF9ocr/outputs/sdk-download/root"
OUT="$HOME/project16-exp/results/EXP04E/run_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT"
exec > >(tee "$OUT/summary.txt") 2>&1
printf 'EXP04E | %s\nResults: %s\n' "$(date -Is)" "$OUT"
if command -v fuser >/dev/null && fuser /dev/video11 >/dev/null 2>&1; then echo 'Encoder busy'; exit 1; fi
for f in exp04e.cpp exp04e.sh exp04e_verify.py; do cp "$HERE/$f" "$OUT/"; done
g++ -O2 -Wall -Wextra -std=c++17 -I"$SDK/usr/include" "$OUT/exp04e.cpp" -L"$SDK/usr/lib/aarch64-linux-gnu" -lEGL -lGLESv2 -o "$OUT/exp04e"
ldd "$OUT/exp04e"
vcgencmd measure_temp; vcgencmd get_throttled
printf 'case,width,height,mode,encoder_rc,verify_rc\n' > "$OUT/cases.csv"
i=0
for size in 960x540 1280x720; do
 w=${size%x*}; h=${size#*x}
 for mode in copy direct; do
  i=$((i+1)); name="E${i}_${size}_${mode}"; d="$OUT/$name"; mkdir -p "$d"
  echo "========== $name =========="
  rc=0; vr=NA
  EGL_PLATFORM=surfaceless timeout --signal=INT --kill-after=5s 60s "$OUT/exp04e" "$w" "$h" "$mode" 120 "$d/output.h264" > "$d/encoder.log" 2>&1 || rc=$?
  cat "$d/encoder.log"
  if [ "$rc" -eq 0 ]; then
   vr=0; timeout 75s python3 -u "$OUT/exp04e_verify.py" "$d/output.h264" "$w" "$h" 120 > "$d/verify.log" 2>&1 || vr=$?
   cat "$d/verify.log"
  fi
  echo "$name,$w,$h,$mode,$rc,$vr" >> "$OUT/cases.csv"
  sleep 2
 done
done
vcgencmd measure_temp; vcgencmd get_throttled
cat "$OUT/cases.csv"
{ echo '# EXP04E - GPU to V4L2 DMA-BUF interoperability'; echo; echo 'Synthetic GPU shader, AB24 encoder input, four requested CMA slots, 120 unpaced frames per case. Both modes use glFinish; copy mode additionally reads and copies pixels; direct mode renders into imported DMA-BUF without CPU mapping or raw pipe. No camera/IMU, no stabilization warp, no network. Throughput includes startup streaming and drain, not camera FPS. Color dominance checks detect channel swaps, not exact color fidelity. Buffer return is userspace DQBUF observation, not encoder completion latency. No claim about internal driver copies.'; echo; echo 'PASS requires encoder and verifier return codes zero.'; echo '```csv'; cat "$OUT/cases.csv"; echo '```'; } > "$OUT/EXP04E.md"
echo "Results: $OUT"
