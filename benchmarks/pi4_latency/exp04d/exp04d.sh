#!/bin/bash
set -euo pipefail
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT="$HOME/project16-exp"
OUT="$ROOT/results/EXP04D/run_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT"
exec > >(tee "$OUT/summary.txt") 2>&1
printf 'EXP04D | %s\nResults: %s\n' "$(date -Is)" "$OUT"
for c in g++ python3 ffmpeg ffprobe timeout; do command -v "$c" >/dev/null || { echo "Missing $c"; exit 1; }; done
if command -v fuser >/dev/null && fuser /dev/video11 >/dev/null 2>&1; then echo 'Encoder busy; stop the existing workload first.'; exit 1; fi
cp "$HERE/exp04d.cpp" "$OUT/"
cp "$HERE/exp04d.sh" "$OUT/"
g++ -std=c++17 -O2 -Wall -Wextra "$OUT/exp04d.cpp" -o "$OUT/exp04d"
vcgencmd measure_temp || true
vcgencmd get_throttled || true
cat > "$OUT/verify.py" <<'PY'
import sys, subprocess, json
from pathlib import Path
p=Path(sys.argv[1]); w,h,n=map(int,sys.argv[2:]); size=w*h
ids=[]; errors=[]
probe=subprocess.run(['ffprobe','-v','error','-select_streams','v:0','-show_entries','stream=codec_name,width,height','-of','json',str(p)],capture_output=True,text=True)
try:
    stream=json.loads(probe.stdout)['streams'][0]
    if (stream['codec_name'],stream['width'],stream['height']) != ('h264',w,h): errors.append('unexpected codec or dimensions')
except Exception:
    stream={};errors.append('ffprobe failed')
with p.with_suffix('.decode.log').open('wb') as log:
    dec=subprocess.Popen(['ffmpeg','-v','error','-xerror','-i',str(p),'-map','0:v:0','-f','rawvideo','-pix_fmt','gray','-'],stdout=subprocess.PIPE,stderr=log)
    while True:
        b=dec.stdout.read(size)
        if not b: break
        if len(b)!=size: errors.append('partial decoded frame');break
        vals=[]
        for k in range(10):
            x=(2*k+1)*w//20;y=h//2
            samples=[b[yy*w+xx] for yy in range(y-4,y+5) for xx in range(x-4,x+5)]
            vals.append(sum(samples)/len(samples))
        if vals[9]-vals[0]<100: errors.append(f'bad black/white guards at frame {len(ids)}')
        threshold=(vals[9]+vals[0])/2
        ids.append(sum((vals[k+1]>threshold)<<k for k in range(8)))
    dec.stdout.close();rc=dec.wait()
if rc: errors.append(f'ffmpeg exit {rc}')
if ids!=list(range(n)): errors.append('decoded IDs do not equal expected sequence')
result={'codec':stream,'expected_frames':n,'decoded_frames':len(ids),'frame_ids':ids,'errors':errors,'status':'PASS' if not errors else 'FAIL'}
p.with_suffix('.verify.json').write_text(json.dumps(result,indent=2)+'\n')
print('decoded_frames=',len(ids),'frame_id_check=', 'PASS' if ids==list(range(n)) else 'FAIL','verification=',result['status'], 'errors=',errors)
sys.exit(bool(errors))
PY
printf 'case,width,height,format,encoder_rc,verify_rc\n' > "$OUT/cases.csv"
for size in 960x540 1280x720; do
    w=${size%x*}; h=${size#*x}
    for format in NV12 AB24 BGR4; do
        case="${size}_${format}"; mkdir -p "$OUT/$case"; d="$OUT/$case"
        echo "========== $case =========="
        rc=0; vr=NA
        timeout --signal=INT --kill-after=5s 45s "$OUT/exp04d" "$w" "$h" "$format" 120 "$d/output.h264" 2>&1 | tee "$d/encoder.log" || rc=${PIPESTATUS[0]}
        if [ "$rc" -eq 0 ]; then
            vr=0; timeout 45s python3 "$OUT/verify.py" "$d/output.h264" "$w" "$h" 120 || vr=$?
        fi
        printf '%s,%s,%s,%s,%s,%s\n' "$case" "$w" "$h" "$format" "$rc" "$vr" >> "$OUT/cases.csv"
        sleep 1
    done
done
vcgencmd measure_temp || true
vcgencmd get_throttled || true
cat "$OUT/cases.csv"
{
  echo '# EXP04D - V4L2 DMA-BUF encoding'; echo
  echo 'Purpose: verify CMA-backed raw input via V4L2_MEMORY_DMABUF with changing grayscale frame IDs. No camera, GPU or network. Coded capture uses MMAP.'; echo
  echo '120 frames per case; unpaced encoding workload, 30 FPS codec configuration, 4 Mbit/s requested. Workload FPS includes CPU fill and drain; not camera FPS or encoder-only latency.'; echo
  echo 'PASS requires encoder and decode/ID verifier exit codes both zero. Grayscale checks do not establish RGB channel order or color fidelity. No conclusion about internal driver copies.'; echo
  echo '```csv'; cat "$OUT/cases.csv"; echo '```'
} > "$OUT/EXP04D.md"
echo "Results: $OUT"
