#!/usr/bin/env python3
"""Recover existing EXP05C1B0 data. No encoder run, no original file changes."""
import argparse, csv, json, math, re, statistics, subprocess, tempfile, traceback
from datetime import datetime
from pathlib import Path

N,W,H=840,960,540
Y=W*H; SIZE=Y*3//2
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('run',type=Path)
p.add_argument('--timing-only',action='store_true')
a=p.parse_args(); run=a.run.resolve(strict=True)
out=run/('recovery_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'));out.mkdir()
print('Recovery results:',out,flush=True)

def rows(path):
    with path.open(newline='') as f:return list(csv.DictReader(f))
def dist(values):
    v=sorted(float(x) for x in values)
    if not v or not all(math.isfinite(x) for x in v):raise ValueError('empty/non-finite distribution')
    def q(p):
        i=(len(v)-1)*p; lo=int(i);hi=min(lo+1,len(v)-1);return v[lo]+(v[hi]-v[lo])*(i-lo)
    return dict(p50=q(.5),p95=q(.95),p99=q(.99),max=v[-1])
def intervals(v):return [b-a for a,b in zip(v,v[1:])]
def dump(name,obj): (out/name).write_text(json.dumps(obj,indent=2,allow_nan=False)+'\n')
def write_csv(name,records):
    if not records:return
    fields=list(dict.fromkeys(k for r in records for k in r))
    with (out/name).open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(records)

# Save original verifier error evidence, without interpreting or changing its files.
with (out/'original_verification_errors.txt').open('w') as f:
    for log in sorted(run.glob('repeat*/**/verification.log')):
        f.write(f'\n=== {log.relative_to(run)} ===\n'+log.read_text(errors='replace')+'\n')
print('Original verification logs:',out/'original_verification_errors.txt',flush=True)
records=[];errors=[];cases=[]
ids=list(range(N)); expected=[i//30*1000000+(i%30)*1000000//30 for i in ids]
for rep in sorted(run.glob('repeat[0-9]*')):
    for scheduler in ('legacy','event'):
        for mode in ('copy','direct'):
            d=rep/scheduler/mode; path=d/'output.h264'; key=f'{rep.name}_{scheduler}_{mode}'
            try:
                rr=rows(Path(str(path)+'.csv'));ret=rows(Path(str(path)+'.returns.csv'));cap=rows(Path(str(path)+'.capture.csv'))
                if [int(r['frame_id']) for r in rr]!=ids:raise ValueError('submit ID mismatch')
                if sorted(int(r['frame_id']) for r in ret)!=ids:raise ValueError('return ID mismatch')
                slots={int(r['frame_id']):int(r['slot']) for r in rr}
                if any(slots[int(r['frame_id'])]!=int(r['slot']) for r in ret):raise ValueError('returned slot mismatch')
                ts=[int(r['timestamp_us']) for r in cap]; order=ts==expected
                if [int(r['packet_index']) for r in cap]!=list(range(len(cap))):raise ValueError('packet index mismatch')
                if sum(int(r['bytes']) for r in cap)!=path.stat().st_size:raise ValueError('encoded byte count mismatch')
                s=rr[15:-15]; elapsed=[float(r['submit_elapsed_ms']) for r in s]; delta=intervals(elapsed)
                all_delta=intervals([float(r['submit_elapsed_ms']) for r in rr])
                if min(all_delta)<=0:raise ValueError('submission time not increasing')
                row=dict(repeat=rep.name,scheduler=scheduler,path=mode,submitted=len(rr),returned=len(ret),packets=len(cap),timestamp_order=order,steady_fps=(len(s)-1)*1000/(elapsed[-1]-elapsed[0]),peak_busy_slots=max(int(r['busy_slots']) for r in rr),intervals_over_50ms=sum(x>50 for x in delta),intervals_over_100ms=sum(x>100 for x in delta),all_intervals_over_100ms=sum(x>100 for x in all_delta))
                fields={k:[float(r[k]) for r in s] for k in s[0] if k.endswith('_ms') and k!='submit_elapsed_ms'}
                fields.update(buffer_return_ms=[float(r['buffer_return_ms']) for r in ret if 15<=int(r['frame_id'])<N-15],all_buffer_return_ms=[float(r['buffer_return_ms']) for r in ret],submit_interval_ms=delta,all_submit_interval_ms=all_delta)
                if order:fields['submit_to_capture_ms']=[float(r['submit_to_capture_ms']) for r in cap[15:-15]]
                for k,v in fields.items():
                    for stat,value in dist(v).items():row[k+'_'+stat]=value
                log=(d/'encoder.log').read_text()
                for k in ('cpu_pct_one_core','peak_rss_mib'):
                    m=re.search(r'\b'+k+r'=([0-9.]+)',log)
                    row[k]=float(m.group(1)) if m else None
                row['ledger_status']='PASS' if order and row['steady_fps']>=29.7 else 'REVIEW'
                records.append(row);cases.append((rep.name,scheduler,mode,path,key))
            except Exception as e:errors.append(dict(case=key,phase='ledger',error=repr(e)))
write_csv('scheduler_summary.csv',records)
columns=['prepare_total_ms_p95','start_lateness_ms_p95','deadline_lateness_ms_p95','buffer_return_ms_p95','submit_to_capture_ms_p95','all_submit_interval_ms_max','cpu_pct_one_core','peak_busy_slots']
med=[]
for scheduler in ('legacy','event'):
    for mode in ('copy','direct'):
        group=[r for r in records if r['scheduler']==scheduler and r['path']==mode]
        if group:
            med.append(dict(scheduler=scheduler,path=mode,runs=len(group),**{k:statistics.median([r[k] for r in group if r.get(k) is not None]) if any(r.get(k) is not None for r in group) else None for k in columns}))
write_csv('scheduler_medians.csv',med);dump('timing.json',dict(records=records,median_of_run_statistics=med,errors=errors))
print('\nTiming summary: steady frames 15..824, ms except CPU and slots',flush=True)
print((out/'scheduler_medians.csv').read_text() if med else 'No valid timing rows',flush=True)
if errors:print('Ledger errors:',errors,flush=True)
quality=[];decodes={};status='NOT_RUN'
if not a.timing_only:
    try:
        import numpy as np
        ref=run/'repeat1'/'legacy'/'reference'/'stabilized.mp4'
        def decode(path,key,target):
            fmt=['-f','h264'] if path.suffix=='.h264' else []
            print('Decoding',key,flush=True)
            with (out/(key+'.decode.log')).open('wb') as f:
                subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-hwaccel','none','-c:v','h264','-threads','2',*fmt,'-i',str(path),'-map','0:v:0','-an','-fps_mode','passthrough','-pix_fmt','yuv420p','-f','rawvideo','-threads:v','1',str(target)],stderr=f,check=True,timeout=300)
            stream=json.loads(subprocess.check_output(['ffprobe','-v','error',*fmt,'-select_streams','v:0','-show_entries','stream=codec_name,width,height,color_range,color_space,color_transfer,color_primaries','-of','json',str(path)],text=True,timeout=30))['streams'][0]
            if (stream['codec_name'],stream['width'],stream['height'])!=('h264',W,H):raise ValueError('geometry mismatch '+key)
            if target.stat().st_size!=N*SIZE:raise ValueError('decoded frame count mismatch '+key)
            decodes[key]=dict(frames=N,stream=stream)
        def compare(left,right,lp,rp,strict):
            x=np.memmap(lp,dtype=np.uint8,mode='r',shape=(N,SIZE));z=np.memmap(rp,dtype=np.uint8,mode='r',shape=(N,SIZE))
            planes={k:dict(mae=[],bias=[],mse=[]) for k in 'YUV'};exact=0
            for i in range(N):
                d=x[i].astype(np.int16)-z[i].astype(np.int16);exact+=int(not np.any(d))
                for k,sl in [('Y',slice(0,Y)),('U',slice(Y,Y+Y//4)),('V',slice(Y+Y//4,SIZE))]:
                    v=d[sl];m=planes[k];m['mae'].append(float(np.abs(v).mean()));m['bias'].append(float(v.mean()));m['mse'].append(float(np.square(v.astype(np.float32)).mean()))
            summary={}
            for k,m in planes.items():
                mse=statistics.mean(m['mse']);summary[k]=dict(mean_mae=statistics.mean(m['mae']),p95_frame_mae=dist(m['mae'])['p95'],max_frame_mae=max(m['mae']),mean_signed_difference=statistics.mean(m['bias']),psnr_db=10*math.log10(255**2/mse) if mse else None)
            passed=all(m['mean_mae']<=(1 if strict else 3) and abs(m['mean_signed_difference'])<=(1 if strict else 2) and m['max_frame_mae']<=(4 if strict else 8) for m in summary.values())
            result=dict(left=left,right=right,exact_decoded_frames=exact,planes=summary,status='PASS' if passed else 'REVIEW');quality.append(result)
            print(left,'vs',right,result['status'],'Y MAE',round(summary['Y']['mean_mae'],4),'Y PSNR',summary['Y']['psnr_db'],flush=True)
            del x,z
        with tempfile.TemporaryDirectory(prefix='decode_',dir=out) as t:
            t=Path(t);rp=t/'reference.yuv';decode(ref,'reference',rp)
            for rep in sorted(set(c[0] for c in cases)):
                valid={}
                for r,s,m,path,key in cases:
                    if r!=rep:continue
                    target=t/(key+'.yuv')
                    try:
                        decode(path,key,target);compare('reference',key,rp,target,False);valid[(s,m)]=(key,target)
                    except Exception as e:errors.append(dict(case=key,phase='decode/compare',error=repr(e),traceback=traceback.format_exc()))
                for first,second in [(('legacy','copy'),('legacy','direct')),(('event','copy'),('event','direct')),(('legacy','copy'),('event','copy')),(('legacy','direct'),('event','direct'))]:
                    if first in valid and second in valid:
                        lk,lp=valid[first];rk,rrp=valid[second]
                        try:compare(lk,rk,lp,rrp,True)
                        except Exception as e:errors.append(dict(case=lk+'__'+rk,phase='compare',error=repr(e)))
                for path in t.glob(rep+'_*.yuv'):path.unlink()
        status='PASS' if not errors and len(decodes)==len(cases)+1 and all(q['status']=='PASS' for q in quality) and all(r['ledger_status']=='PASS' for r in records) else 'REVIEW' if not errors else 'FAIL'
    except Exception as e:
        errors.append(dict(phase='verification',error=repr(e),traceback=traceback.format_exc()));status='FAIL'
if not records or errors:status='FAIL'
dump('verification.json',dict(status=status,decodes=decodes,comparisons=quality,errors=errors,scope='Existing saved encoder outputs and ledgers; no new benchmark. Pixel comparison is after lossy encoding; no optical or full pipeline latency claim.'))
with (out/'EXP05C1B0_recovery.md').open('w') as f:
    f.write('# EXP05C.1b.0 recovery\n\nOriginal run preserved: '+str(run)+'\n\nStatus: '+status+'\n\nTiming uses existing logs, excludes first/last 15 frames except all-frame stall metrics. QBUF-to-DQBUF is an application observation. No encoder rerun.\n\n')
    f.write('| Scheduler | Path | Runs | Prep P95 | Return P95 | Capture P95 | CPU (%) |\n|---|---|---:|---:|---:|---:|---:|\n')
    for m in med:
        def fm(k):return 'NA' if m[k] is None else f'{m[k]:.3f}'
        f.write(f"| {m['scheduler']} | {m['path']} | {m['runs']} | {fm('prepare_total_ms_p95')} | {fm('buffer_return_ms_p95')} | {fm('submit_to_capture_ms_p95')} | {fm('cpu_pct_one_core')} |\n")
    f.write('\nDecode/color status: '+status+'; see verification.json for per-case detail.\n')
print('Verification:',status,flush=True)
for e in errors:print(e,flush=True)
print('Results:',out,flush=True)
raise SystemExit(1 if status=='FAIL' else 2 if status=='REVIEW' else 0)
