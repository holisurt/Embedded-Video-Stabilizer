#!/usr/bin/env bash
set -euo pipefail
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
PREV="$HOME/project16-exp/results/EXP05C1/run_20261221_122557"
BASE="$HOME/project16-exp/results/EXP05C0/run_20261221_120735/stabilized"
SDK="$HOME/project16-day2/run.xvPF9ocr/outputs/sdk-download/root"
REF="$PREV/reference"
REPEATS=${REPEATS:-2}
[[ "$REPEATS" =~ ^[1-3]$ ]] || { echo 'REPEATS must be 1, 2 or 3'; exit 2; }
OUT="$HOME/project16-exp/results/EXP05C1B0/run_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT"
exec > >(tee "$OUT/summary.txt") 2>&1
printf 'EXP05C1B0 | %s | %s\n' "$(date -Is)" "$OUT"
cp "$HERE/exp05c1b0.cpp" "$HERE/exp05c1b0_verify.py" "$0" "$OUT/"
cat > "$OUT/EXP05C1B0.md" <<'EOF'
# EXP05C.1b.0 - Encoder buffer scheduling

## Question
Can a cooperative nonblocking service loop reduce observed QBUF-to-DQBUF delay and submission stalls without changing the image path or encoder settings?

## Design
Use existing EXP05C.1a preencode BGRA (840 frames, 960x540) and reference H.264 MP4. No camera, pose changes, Fused Shader or original project modification. Legacy primes all input slots at 30 FPS before STREAMON and refills inside DQBUF. Event primes one frame, drains both queues before submitting a due frame into a free slot; when idle, sleeps until next deadline or polls by a 1 ms timer while work is pending. This is a single-thread cooperative loop, not an independent encoder worker; GL finish and file I/O still block the loop while executing. Keep identical shader, BGR4/ABGR8888 mapping, CMA, four requested raw slots, six capture slots, target 2 Mbps, GOP 30, B frames 0. Measure legacy/copy, legacy/direct, event/copy, event/direct in matched repeated runs. Reverse order on even repeats. Separate pixel audits from performance.

## Metrics and limits
Preparation includes upload/render/sync and copy (if any). Deadline lateness is QBUF minus scheduled frame start, not a missed end-of-period deadline. Start lateness includes scheduling and slot availability; QBUF-to-CAPTURE DQBUF and QBUF-to-OUTPUT DQBUF are application observations, not pure hardware encode time. Buffer occupancy counts QBUF minus observed OUTPUT DQBUF. No original runtime timing or display latency. Color/decoding verification is provisional. C02 remains FAIL. No changes to original stabilization files. Compare within this run; do not directly subtract isolated timings from EXP05C0. File cache and driver variation may influence results; no forced cache eviction. A 1 ms service timer can increase CPU wakeups.
EOF
python3 - "$REF" "$BASE" "$PREV" <<'PY'
import csv,json,sys
from pathlib import Path
ref,base,prev=map(Path,sys.argv[1:]); n=840
keys='frame_id sensor_ns observed_ns status reason phase output_index lookahead_sensor_ns lookahead_observed_ns valid_pixels qw qx qy qz sw sx sy sz h00 h01 h02 h10 h11 h12 h20 h21 h22'.split()
def rows(p):
    with (p/'frames.csv').open() as f:return [[r[k] for k in keys] for r in csv.DictReader(f)]
a,b=rows(ref),rows(base)
assert len(a)==len(b)==n and a==b,'reference differs from baseline'
assert (ref/'preencode.bgra').stat().st_size==n*960*540*4
assert (ref/'valid.mask').stat().st_size==n*960*540
assert json.loads((prev/'verification.json').read_text())['status']=='PASS'
assert (ref/'stabilized.mp4').is_file()
print('Existing reference: lineage/pose/homography/valid pixel counts EXACT; previous verification PASS')
PY
python3 -c 'import numpy'
sha256sum "$REF/preencode.bgra" "$REF/valid.mask" "$REF/frames.csv" "$REF/stabilized.mp4" "$OUT/exp05c1b0.cpp" > "$OUT/provenance.sha256"
if command -v fuser >/dev/null && fuser /dev/video11 >/dev/null 2>&1; then echo 'Encoder busy'; exit 1; fi
avail=$(df -Pk "$OUT" | awk 'NR==2{print $4}'); test "$avail" -gt 3000000 || { echo 'Need at least 3 GB free'; exit 1; }
vcgencmd measure_temp; vcgencmd get_throttled
g++ -O2 -Wall -Wextra -std=c++17 -pthread -I"$SDK/usr/include" "$OUT/exp05c1b0.cpp" -L"$SDK/usr/lib/aarch64-linux-gnu" -lEGL -lGLESv2 -o "$OUT/exp05c1b0"
printf 'repeat,scheduler,path,phase,exit_code\n' > "$OUT/cases.csv"
run_case(){
 local repeat=$1 scheduler=$2 mode=$3 phase=$4 dir=$5 n=840 pace=paced rc=0
 if [[ "$phase" == audit ]]; then n=12; pace=unpaced; fi
 mkdir -p "$dir"
 echo "========== repeat=$repeat scheduler=$scheduler path=$mode phase=$phase =========="
 EGL_PLATFORM=surfaceless timeout --signal=INT --kill-after=5s 150s "$OUT/exp05c1b0" 960 540 "$mode" "$n" "$dir/output.h264" "$REF/preencode.bgra" "$pace" "$phase" "$scheduler" > "$dir/encoder.log" 2>&1 || rc=$?
 cat "$dir/encoder.log"
 printf '%s,%s,%s,%s,%s\n' "$repeat" "$scheduler" "$mode" "$phase" "$rc" >> "$OUT/cases.csv"
 if [[ "$rc" != 0 ]]; then echo "Stopped: encoder case failed; results: $OUT"; exit "$rc"; fi
 vcgencmd measure_temp; vcgencmd get_throttled
}
for mode in copy direct; do
 run_case 0 event "$mode" audit "$OUT/audit_event_$mode"
done
for ((r=1;r<=REPEATS;r++)); do
 for sched in legacy event; do
  mkdir -p "$OUT/repeat$r/$sched"
  ln -s "$REF" "$OUT/repeat$r/$sched/reference"
 done
 if (( r%2==1 )); then order=(legacy:copy event:copy legacy:direct event:direct); else order=(event:direct legacy:direct event:copy legacy:copy); fi
 for entry in "${order[@]}"; do
  sched=${entry%:*}; mode=${entry#*:}
  run_case "$r" "$sched" "$mode" measure "$OUT/repeat$r/$sched/$mode"
 done
done
# Run decode verification only after all performance cases (no concurrent decoder load).
verify_rc=0
for ((r=1;r<=REPEATS;r++)); do
 for sched in legacy event; do
  rc=0; python3 "$OUT/exp05c1b0_verify.py" "$OUT/repeat$r/$sched" > "$OUT/repeat$r/$sched/verification.log" 2>&1 || rc=$?
  printf '%s,%s,both,verify,%s\n' "$r" "$sched" "$rc" >> "$OUT/cases.csv"
  if ((rc!=0&&rc!=2)); then verify_rc=1; elif ((rc==2&&verify_rc==0)); then verify_rc=2; fi
 done
done
python3 - "$OUT" "$REPEATS" <<'PY'
import csv,json,re,sys,statistics
from pathlib import Path
p=Path(sys.argv[1]); reps=int(sys.argv[2]); records=[]
for i in range(1,reps+1):
 for sched in ('legacy','event'):
  root=p/f'repeat{i}'/sched
  if not (root/'verification.json').is_file():
   print(f'{i} {sched} verification missing; inspect verification.log'); continue
  result=json.loads((root/'verification.json').read_text())
  if result.get('status')=='FAIL':
   print(f'{i} {sched} verification FAIL: {result.get("error")}'); continue
  for mode in ('copy','direct'):
   v=result['modes'][mode]; t=v['timing']; log=(root/mode/'encoder.log').read_text()
   row={'repeat':i,'scheduler':sched,'path':mode,'status':result['status'],'fps':v['steady_submit_fps'],'decoded':v['decoded_frames'],'timestamp_order':v['capture_timestamp_exact_order'],'peak_busy_slots':v['peak_busy_slots'],'intervals_over_50ms':v['intervals_over_50ms'],'intervals_over_100ms':v['intervals_over_100ms']}
   for k in ('prepare_total_ms','deadline_lateness_ms','start_lateness_ms','buffer_return_ms','submit_to_capture_ms','submit_interval_ms','all_submit_interval_ms','file_read_ms'):
    for q in ('p50','p95','p99','max'):row[k+'_'+q]=t.get(k,{}).get(q)
   for k in ('cpu_pct_one_core','peak_rss_mib'):
    m=re.search(r'\b'+k+r'=([0-9.]+)',log);row[k]=float(m.group(1)) if m else None
   records.append(row)
if records:
 with (p/'scheduler_summary.csv').open('w') as f:
  writer=csv.DictWriter(f,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
 cols=['prepare_total_ms_p95','deadline_lateness_ms_p95','buffer_return_ms_p95','submit_to_capture_ms_p95','submit_interval_ms_max','cpu_pct_one_core','peak_busy_slots']
 print('\nPer-run statistics (ms unless indicated):')
 print('repeat,scheduler,path,status,decoded,fps,'+','.join(cols)+',intervals_over_100ms')
 for r in records:
  print(','.join(str(r[k]) for k in ('repeat','scheduler','path','status','decoded'))+f",{r['fps']:.3f},"+','.join('NA' if r[k] is None else f'{r[k]:.3f}' for k in cols)+f",{r['intervals_over_100ms']}")
 print('\nMedian of per-run statistics (ms unless indicated):')
 print('scheduler,path,'+','.join(cols))
 med=[]
 for sched in ('legacy','event'):
  for mode in ('copy','direct'):
   group=[r for r in records if r['scheduler']==sched and r['path']==mode]
   if not group:continue
   m={k:statistics.median([r[k] for r in group if r[k] is not None]) if any(r[k] is not None for r in group) else None for k in cols}
   med.append(dict(scheduler=sched,path=mode,runs=len(group),**m))
   print(sched+','+mode+','+','.join('NA' if m[k] is None else f'{m[k]:.3f}' for k in cols))
 (p/'scheduler_summary.json').write_text(json.dumps({'runs':records,'median_of_run_statistics':med},indent=2)+'\n')
 with (p/'EXP05C1B0.md').open('a') as f:
  f.write('\n## Results\n\n| Scheduler | Path | Runs | Prep P95 (ms) | QBUF-to-raw-return P95 (ms) | QBUF-to-capture P95 (ms) | CPU one-core (%) |\n|---|---|---:|---:|---:|---:|---:|\n')
  for m in med:
   def fm(k):return 'NA' if m[k] is None else f'{m[k]:.3f}'
   f.write(f"| {m['scheduler']} | {m['path']} | {m['runs']} | {fm('prepare_total_ms_p95')} | {fm('buffer_return_ms_p95')} | {fm('submit_to_capture_ms_p95')} | {fm('cpu_pct_one_core')} |\n")
else: print('No successful verification summaries; inspect verification logs.')
PY
cat "$OUT/cases.csv"
echo "Verification exit: $verify_rc (0 PASS, 2 REVIEW, 1 FAIL)"
echo "Results: $OUT"
exit "$verify_rc"
