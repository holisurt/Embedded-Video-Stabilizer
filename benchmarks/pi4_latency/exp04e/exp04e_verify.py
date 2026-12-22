import sys, subprocess, json, csv, statistics
from pathlib import Path
import numpy as np
p=Path(sys.argv[1]); w,h,n=map(int,sys.argv[2:]); errors=[]; ids=[]; margins=[]
probe=subprocess.run(['ffprobe','-v','error','-f','h264','-select_streams','v:0','-show_entries','stream=codec_name,width,height','-of','json',str(p)],capture_output=True,text=True,timeout=15)
try:
    stream=json.loads(probe.stdout)['streams'][0]
    if probe.returncode or (stream['codec_name'],stream['width'],stream['height'])!=('h264',w,h): errors.append('codec/dimensions')
except Exception: stream={};errors.append('probe failed')
# Decode to a file to avoid the previous pipe hang. No frame duplication.
raw=p.with_suffix('.rgb.tmp')
try:
    with p.with_suffix('.decode.log').open('wb') as log:
        dec=subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-xerror','-hwaccel','none','-c:v','h264','-threads','2','-f','h264','-i',str(p),'-map','0:v:0','-fps_mode','passthrough','-f','rawvideo','-pix_fmt','rgb24','-threads:v','1',str(raw)],stderr=log,timeout=45)
    if dec.returncode: errors.append(f'decode rc={dec.returncode}')
    with raw.open('rb') as f:
        while True:
            b=f.read(w*h*3)
            if not b: break
            if len(b)!=w*h*3: errors.append('partial frame');break
            a=np.frombuffer(b,np.uint8).reshape(h,w,3)
            def patch(x,y): return a[y-6:y+7,x-6:x+7].mean(axis=(0,1))
            vals=[patch((2*k+1)*w//20,h//2).mean() for k in range(10)]
            if vals[9]-vals[0]<100: errors.append(f'guards frame {len(ids)}')
            threshold=(vals[9]+vals[0])/2
            ids.append(sum(int(vals[k+1]>threshold)<<k for k in range(8)))
            for k in range(3):
                v=patch((2*k+1)*w//6,h//8); margin=float(v[k]-max(v[j] for j in range(3) if j!=k));margins.append(margin)
                if margin<80: errors.append(f'color order frame {len(ids)-1} patch {k}: {v.tolist()}')
except Exception as e: errors.append(repr(e))
finally: raw.unlink(missing_ok=True)
if ids!=list(range(n)): errors.append('frame IDs differ')
result={'codec':stream,'expected_frames':n,'decoded_frames':len(ids),'frame_ids':ids,'min_color_dominance':min(margins,default=None),'errors':errors,'status':'PASS' if not errors else 'FAIL'}
p.with_suffix('.verify.json').write_text(json.dumps(result,indent=2)+'\n')
print('decoded_frames=',len(ids),'frame_id_check=',ids==list(range(n)),'color_check=',bool(margins) and min(margins)>=80,'verification=',result['status'],'errors=',errors[:10])
for file in [Path(str(p)+'.csv'),Path(str(p)+'.returns.csv')]:
    with file.open() as f: rows=list(csv.DictReader(f))
    if len(rows)!=n or sorted(int(r['frame_id']) for r in rows)!=list(range(n)): errors.append('ledger mismatch '+file.name)
    for key in rows[0] if rows else []:
        if key.endswith('_ms'):
            a=np.array([float(r[key]) for r in rows]);print(f'{key}: P50={np.percentile(a,50):.3f} P95={np.percentile(a,95):.3f} P99={np.percentile(a,99):.3f} max={a.max():.3f}')
result.update(errors=errors,status='PASS' if not errors else 'FAIL');p.with_suffix('.verify.json').write_text(json.dumps(result,indent=2)+'\n');sys.exit(bool(errors))
