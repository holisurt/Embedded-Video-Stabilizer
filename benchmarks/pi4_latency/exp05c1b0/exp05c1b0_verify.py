#!/usr/bin/env python3
"""Offline verification only; never runs concurrently with timed encoder work."""
import csv, json, subprocess, sys
from pathlib import Path
import numpy as np

root=Path(sys.argv[1]); n=840; w=960; h=540; ysize=w*h; size=ysize*3//2
base=root/'reference'/'stabilized.mp4'
files={'reference':base,'copy':root/'copy'/'output.h264','direct':root/'direct'/'output.h264'}

def rows(p):
    with p.open() as f:return list(csv.DictReader(f))
def dist(v):
    a=np.asarray(v,dtype=float)
    return {k:float(np.percentile(a,q)) for k,q in [('p50',50),('p95',95),('p99',99),('max',100)]}

def decode(name,path):
    fmt=['-f','h264'] if path.suffix=='.h264' else []
    cmd=['ffmpeg','-nostdin','-v','error','-xerror','-hwaccel','none','-c:v','h264','-threads','2',*fmt,'-i',str(path),'-map','0:v:0','-an','-fps_mode','passthrough','-pix_fmt','yuv420p','-f','rawvideo','-threads:v','1',str(root/(name+'.yuv.tmp'))]
    with (root/(name+'.decode.log')).open('wb') as log:
        subprocess.run(cmd,stderr=log,check=True,timeout=180)
    probe=subprocess.run(['ffprobe','-v','error',*fmt,'-select_streams','v:0','-show_entries','stream=codec_name,width,height,color_range,color_space,color_transfer,color_primaries','-of','json',str(path)],check=True,capture_output=True,text=True,timeout=30)
    stream=json.loads(probe.stdout)['streams'][0]
    if (stream['codec_name'],stream['width'],stream['height'])!=('h264',w,h):raise ValueError(f'{name}: geometry/codec mismatch')
    f=root/(name+'.yuv.tmp'); count=f.stat().st_size//size
    if f.stat().st_size!=n*size:raise ValueError(f'{name}: decoded count {count}, expected {n}')
    return stream

result={'scope':'Scheduler comparison on output-boundary replay; identity GPU sampling, not live or integrated warp. No outside-lookahead comparison.','frames':n,'modes':{},'comparisons':{}}
try:
    for name,path in files.items():
        result['modes'][name]={'stream':decode(name,path),'decoded_frames':n,'encoded_bytes':path.stat().st_size}
    for name in ('copy','direct'):
        path=files[name]; rr=rows(Path(str(path)+'.csv')); ret=rows(Path(str(path)+'.returns.csv')); cap=rows(Path(str(path)+'.capture.csv'))
        ids=list(range(n)); timestamps=[int(r['timestamp_us']) for r in cap]; expect=[i//30*1000000+(i%30)*1000000//30 for i in ids]
        # Firmware may emit standalone parameter-set buffers; exact packet timestamp parity is reported, not assumed.
        checks={'submit_ids':[int(r['frame_id']) for r in rr]==ids,'return_ids':sorted(int(r['frame_id']) for r in ret)==ids}
        if not all(checks.values()):raise ValueError(f'{name}: buffer ledger mismatch')
        steady=rr[15:-15]; elapsed=[float(r['submit_elapsed_ms']) for r in steady]
        fields=[k for k in rr[0] if k.endswith('_ms') and k!='submit_elapsed_ms']
        timing={k:dist([float(r[k]) for r in steady]) for k in fields}; timing['buffer_return_ms']=dist([float(r['buffer_return_ms']) for r in ret if 15<=int(r['frame_id'])<n-15]);timing['submit_interval_ms']=dist(np.diff(elapsed))
        if timestamps==expect:
            timing['submit_to_capture_ms']=dist([float(r['submit_to_capture_ms']) for r in cap[15:-15]])
        # Record all-frame stalls as well as the steady distribution; timestamps are dequeue observations.
        timing['all_submit_interval_ms']=dist(np.diff([float(r['submit_elapsed_ms']) for r in rr]))
        timing['all_buffer_return_ms']=dist([float(r['buffer_return_ms']) for r in ret])
        result['modes'][name].update(peak_busy_slots=max(int(r['busy_slots']) for r in rr), intervals_over_50ms=sum(x>50 for x in np.diff(elapsed)), intervals_over_100ms=sum(x>100 for x in np.diff(elapsed)), checks=checks,capture_packets=len(cap),capture_timestamp_exact_order=timestamps==expect,steady_submit_fps=(len(elapsed)-1)*1000/(elapsed[-1]-elapsed[0]),timing=timing)
    arrays={k:np.memmap(root/(k+'.yuv.tmp'),dtype=np.uint8,mode='r',shape=(n,size)) for k in files}
    for left,right in [('copy','direct'),('reference','copy'),('reference','direct')]:
        metrics={k:{'mae':[],'bias':[],'mse':[]} for k in ('Y','U','V')}; exact=0
        for i in range(n):
            a=arrays[left][i];b=arrays[right][i];d=a.astype(np.int16)-b.astype(np.int16);exact+=int(np.array_equal(a,b))
            for k,sl in [('Y',slice(0,ysize)),('U',slice(ysize,ysize+ysize//4)),('V',slice(ysize+ysize//4,size))]:
                v=d[sl];m=metrics[k];m['mae'].append(float(np.abs(v).mean()));m['bias'].append(float(v.mean()));m['mse'].append(float(np.square(v.astype(np.float32)).mean()))
        summary={}
        for k,m in metrics.items():
            mse=float(np.mean(m['mse']));summary[k]={'mean_mae':float(np.mean(m['mae'])),'p95_frame_mae':float(np.percentile(m['mae'],95)),'max_frame_mae':max(m['mae']),'mean_signed_difference':float(np.mean(m['bias'])),'psnr_db':float(10*np.log10(255**2/mse)) if mse else None}
        # Provisional screen, not proof of optical quality. Same-encoder arms should be very close.
        limit=1 if left=='copy' else 3
        passed=all(m['mean_mae']<=limit and abs(m['mean_signed_difference'])<= (1 if left=='copy' else 2) and m['max_frame_mae']<= (4 if left=='copy' else 8) for m in summary.values())
        result['comparisons'][left+'__'+right]={'planes':summary,'exact_decoded_frames':exact,'provisional_color_screen': 'PASS' if passed else 'REVIEW'}
    del arrays
    result['status']='PASS' if all(x['provisional_color_screen']=='PASS' for x in result['comparisons'].values()) and all(result['modes'][k]['steady_submit_fps']>=29.7 for k in ('copy','direct')) and all(result['modes'][k]['capture_timestamp_exact_order'] for k in ('copy','direct')) else 'REVIEW'
except Exception as e:
    result['status']='FAIL';result['error']=repr(e)
finally:
    for name in files:(root/(name+'.yuv.tmp')).unlink(missing_ok=True)
(root/'verification.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))
raise SystemExit(0 if result['status']=='PASS' else 2 if result['status']=='REVIEW' else 1)
