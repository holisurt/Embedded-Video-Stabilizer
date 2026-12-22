#!/usr/bin/env bash
set -euo pipefail
DEPLOY="$HOME/project16-xyz-cpp-crop-trial.qN3wlr"
BIN="$DEPLOY/dist/bin/xyz_stabilizer"
PROFILE="$DEPLOY/source/configs/xyz-demo.json"
C01="$DEPLOY/c01"
CAPTURE="$HOME/project16-xyz-cpp/capture-v2-retry"
OUT="$HOME/project16-exp/results/EXP05C0/run_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT"
cp "$0" "$OUT/exp05c0.sh"
exec > >(tee "$OUT/summary.txt") 2>&1
printf 'EXP05C0 | %s | %s\n' "$(date -Is)" "$OUT"
for f in "$BIN" "$PROFILE" "$C01/SHA256SUMS" "$CAPTURE/SHA256SUMS" "$CAPTURE/raw.mp4" "$CAPTURE/frames.csv" "$CAPTURE/imu.csv" "$CAPTURE/capture.json"; do
    test -r "$f" || { echo "Missing: $f"; exit 1; }
done
printf '%s  %s\n' 118dabd189393fc15399d48f063dd420789218b69cc85c2b47d2c825731321c4 "$BIN" | sha256sum -c -
(cd "$C01"; printf '%s  SHA256SUMS\n' 08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
(cd "$CAPTURE"; printf '%s  SHA256SUMS\n' 29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
sha256sum "$BIN" "$PROFILE" "$C01/SHA256SUMS" "$CAPTURE/SHA256SUMS" > "$OUT/provenance.sha256"
cp "$PROFILE" "$OUT/profile.json"
python3 - "$PROFILE" <<'PY'
import json,sys
p=json.load(open(sys.argv[1]))
assert p['image_size']==[960,540] and p['fps']==30
assert p['offset_ns']==18000000 and p['lookahead']==15 and p['zoom']==1.24
assert p['strength']==1 and p['c02_validation']=='FAIL'
print('Profile:',json.dumps(p))
PY
ldd "$BIN" | tee "$OUT/ldd.txt"
if grep -q 'not found' "$OUT/ldd.txt"; then exit 1; fi
vcgencmd measure_temp
vcgencmd get_throttled
printf 'layout,runtime_rc,decode_rc,probe_rc,summary_rc\n' > "$OUT/cases.csv"
for layout in stabilized paired; do
    echo "========== $layout =========="
    RUN="$OUT/$layout"
    rc=0; dec=99; probe=99; stats=99
    EGL_PLATFORM=surfaceless timeout --signal=INT --kill-after=10s 180s "$BIN" replay \
      --video "$CAPTURE/raw.mp4" --frames "$CAPTURE/frames.csv" \
      --imu "$CAPTURE/imu.csv" --capture "$CAPTURE/capture.json" \
      --profile "$PROFILE" --c01 "$C01" --layout "$layout" \
      --backend v3d --encoder hardware --i420 libyuv --pace realtime \
      --dump no --stamp no --output "$RUN" > "$OUT/$layout.runtime.log" 2>&1 || rc=$?
    cat "$OUT/$layout.runtime.log"
    if [[ "$rc" == 0 ]]; then
        dec=0; probe=0; stats=0
        timeout 90s ffmpeg -nostdin -hide_banner -loglevel error -xerror -hwaccel none \
          -c:v h264 -threads 2 -i "$RUN/stabilized.mp4" -map 0:v:0 -an -f null - \
          > "$RUN/strict_decode.log" 2>&1 || dec=$?
        timeout 90s ffprobe -v error -select_streams v:0 -count_frames \
          -show_entries stream=codec_name,width,height,avg_frame_rate,nb_read_frames \
          -of json "$RUN/stabilized.mp4" > "$RUN/probe.json" 2> "$RUN/probe_verify.log" || probe=$?
        python3 - "$RUN" "$layout" "$dec" "$probe" <<'PY' || stats=$?
import csv,json,sys,statistics
from pathlib import Path
p=Path(sys.argv[1]); layout=sys.argv[2]; dec,probe=map(int,sys.argv[3:])
m=json.loads((p/'metrics.json').read_text())
rows=list(csv.DictReader((p/'frames.csv').open()))
kept=[r for r in rows if r['status']=='stabilized']
n=lambda r,k:int(r[k])
steady=[r for r in kept if n(r,'lookahead_sensor_ns')-n(r,'sensor_ns')>=470_000_000]
def dist(vals):
    a=sorted(vals)
    if not a: return None
    def q(x):
        i=(len(a)-1)*x; j=int(i); return a[j]+(a[min(j+1,len(a)-1)]-a[j])*(i-j)
    return {'n':len(a),'p50_ms':q(.5)/1e6,'p95_ms':q(.95)/1e6,'p99_ms':q(.99)/1e6,'max_ms':a[-1]/1e6}
fields=['pose_ns','rectify_ns','warp_ns','upload_ns','draw_ns','readback_ns','compose_ns','i420_ns','pipe_ns']
timing={f:dist([n(r,f) for r in steady]) for f in fields}
for name,hi,lo in [('lookahead_hold','latest_arrival_ns','arrival_ns'),('outside_lookahead','submitted_ns','latest_arrival_ns'),('render_queue_wait','render_start_ns','ready_ns')]:
    timing[name]=dist([n(r,hi)-n(r,lo) for r in steady])
intervals=[n(b,'submitted_ns')-n(a,'submitted_ns') for a,b in zip(steady,steady[1:]) if n(b,'output_index')==n(a,'output_index')+1]
fps=1e9/statistics.mean(intervals) if intervals and statistics.mean(intervals)>0 else None
video={}
if probe==0: video=json.loads((p/'probe.json').read_text())['streams'][0]
width=1920 if layout=='paired' else 960
checks={'decode':dec==0,'video':video.get('codec_name')=='h264' and video.get('width')==width and video.get('height')==540 and video.get('avg_frame_rate')=='30/1' and str(video.get('nb_read_frames'))=='840','frames':len(rows)==len(kept)==m['submitted_frames']==840,'source_ids_unique':len({r['frame_id'] for r in kept})==len(kept),'output_indices':[int(r['output_index']) for r in kept]==list(range(840)),'no_invalid_dropped':m['invalid_frames']==m['dropped_frames']==0,'v3d':'V3D' in m['renderer'],'hardware_log':'bcm2835-codec' in (p/'encoder.log').read_text(errors='replace'),'steady_fps':fps is not None and fps>=29.7}
# Ledger verification is not a decoded pixel or visible-marker comparison.
result={'layout':layout,'status':'PASS' if all(checks.values()) else 'FAIL','checks':checks,'steady_frames':len(steady),'steady_submit_fps':fps,'steady_submit_interval':dist(intervals),'timing':timing,'video':video,'runtime':m,'invalid_pixel_frames':sum(n(r,'valid_pixels')<960*540 for r in kept),'worst_invalid_fraction':max((1-n(r,'valid_pixels')/(960*540) for r in kept),default=None),'note':'Replay clocks differ from original sensor clock; no sensor-to-pipe subtraction. Timing excludes dump and decode verification.'}
(p/'baseline_summary.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,indent=2))
raise SystemExit(0 if result['status']=='PASS' else 1)
PY
    fi
    printf '%s,%s,%s,%s,%s\n' "$layout" "$rc" "$dec" "$probe" "$stats" >> "$OUT/cases.csv"
    vcgencmd measure_temp
    vcgencmd get_throttled
done
python3 - "$OUT" <<'PY'
import csv,json,sys
from pathlib import Path
p=Path(sys.argv[1]); cases=list(csv.DictReader((p/'cases.csv').open()))
lines=['# EXP05C.0 — Native C++ baseline','', 'Pinned existing crop-trial executable and sealed 840-frame replay. No source or profile changes.', '', '| Layout | Status | Steady FPS | Outside lookahead P50 / P95 (ms) | RSS MiB |','|---|---|---:|---:|---:|']
for c in cases:
    f=p/c['layout']/'baseline_summary.json'
    if not f.exists(): lines.append(f"| {c['layout']} | FAIL / incomplete | — | — | — |"); continue
    r=json.loads(f.read_text()); t=r['timing']['outside_lookahead'] or {}; fps=r['steady_submit_fps']; rss=r['runtime']['peak_self_rss_kib']/1024
    pair=' / '.join(f'{t[k]:.3f}' if k in t else 'N/A' for k in ['p50_ms','p95_ms'])
    lines.append(f"| {c['layout']} | {r['status']} | {fps if fps is not None else 'N/A'} | {pair} | {rss:.2f} |")
lines.extend(['','Replay only. No physical display latency, pixel parity, or visible ID check. C02 remains FAIL.','Original files and prior runs remain unchanged.'])
(p/'EXP05C0.md').write_text('\n'.join(lines)+'\n'); print('\n'.join(lines))
PY
cat "$OUT/cases.csv"
echo "Results: $OUT"
awk -F, 'NR>1 && ($2!=0 || $3!=0 || $4!=0 || $5!=0){bad=1} END{exit bad}' "$OUT/cases.csv"
