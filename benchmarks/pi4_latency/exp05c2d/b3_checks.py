#!/usr/bin/env python3
"""Reused B3 verification helpers (no runtime or fixture generation invoked)."""
import argparse, csv, hashlib, json, math, os, re, shutil, statistics, subprocess, tempfile, time, traceback, zipfile
from pathlib import Path
from datetime import datetime

W,H,N = 960,540,840
PIX = W*H
KEYS = 'frame_id sensor_ns observed_ns status reason phase output_index lookahead_sensor_ns lookahead_observed_ns valid_pixels qw qx qy qz sw sx sy sz h00 h01 h02 h10 h11 h12 h20 h21 h22'.split()
BGRA = 'b13e21c7581386624533c1c8b303411e5f5ca72b7d143a877b9deac43c2947c5'
MASK = 'b27decd8027cb08e3e184b3accc8ac5a2908517ffef97e2ef1b275a80eb60fe9'
C01_MAN = '08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f'
CAP_MAN = '29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad'

def need(ok, msg):
    if not ok: raise ValueError(msg)

def digest(p):
    with Path(p).open('rb') as f:
        h=hashlib.sha256()
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
        return h.hexdigest()

def load(p):return json.loads(Path(p).read_text())
def save(p,d):Path(p).write_text(json.dumps(d,indent=2,allow_nan=False)+'\n')
def rows(p):
    with Path(p).open(newline='') as f:return list(csv.DictReader(f))
def writecsv(p, data):
    need(data,'empty CSV '+str(p))
    with Path(p).open('w',newline='') as f:
        wr=csv.DictWriter(f,fieldnames=list(data[0]));wr.writeheader();wr.writerows(data)
def lineage(r):return [tuple(x[k] for k in KEYS) for x in r]
def i(x,k):return int(x[k])

def dist(ns):
    a=sorted(ns);need(a and a[0]>=0 and all(math.isfinite(x) for x in a),'invalid timing distribution')
    def q(p):
        j=(len(a)-1)*p/100;k=int(j);return (a[k]+(a[min(k+1,len(a)-1)]-a[k])*(j-k))/1e6
    return dict(p50=q(50),p95=q(95),p99=q(99),max=q(100))

def manifest(directory, expected, log):
    p=directory/'SHA256SUMS';need(digest(p)==expected,'manifest mismatch '+str(p))
    with log.open('w') as f:subprocess.run(['sha256sum','--strict','-c','SHA256SUMS'],cwd=directory,stdout=f,stderr=subprocess.STDOUT,check=True)

def decode_hashes(p,out,name,n):
    stream=json.loads(subprocess.run(['ffprobe','-v','error','-f','h264','-select_streams','v:0','-show_entries','stream=codec_name,width,height,pix_fmt,color_range,color_space,color_transfer,color_primaries','-of','json',str(p)],capture_output=True,text=True,check=True,timeout=60).stdout)['streams'][0]
    need((stream['codec_name'],stream['width'],stream['height'])==('h264',W,H),'decoded stream format '+name)
    target=out/(name+'.framehash');log=out/(name+'.decode.log')
    with log.open('wb') as f:
        subprocess.run(['ffmpeg','-nostdin','-n','-v','error','-xerror','-hwaccel','none','-c:v','h264','-threads','2','-f','h264','-i',str(p),'-map','0:v:0','-an','-fps_mode','passthrough','-pix_fmt','yuv420p','-c:v','rawvideo','-threads:v','1','-f','framehash','-hash','sha256',str(target)],stderr=f,check=True,timeout=180)
    hashes=[]
    for line in target.read_text().splitlines():
        if not line or line.startswith('#'):continue
        parts=[v.strip() for v in line.split(',')]
        need(len(parts)==6 and int(parts[4])==PIX*3//2 and re.fullmatch('[0-9a-fA-F]{64}',parts[5]),'invalid framehash record '+name)
        hashes.append(parts[5].lower())
    need(len(hashes)==n,f'{name} decoded {len(hashes)}/{n}')
    return hashes,stream

def inspect(p,direct,audit,expected=None,fixture=None):
    name=p.name;m=load(p/'metrics.json');r=rows(p/'frames.csv')
    need(len(r)==N and [i(x,'frame_id') for x in r]==list(range(N)),name+' all source IDs')
    kept=[x for x in r if x['status']=='stabilized'];bad=[x for x in r if x['status']=='invalid'];n=len(kept)
    need(n>0 and n+len(bad)==N and n==m['submitted_frames'] and len(bad)==m['invalid_frames'] and m['dropped_frames']==0 and 'V3D' in m['renderer'],name+' decisions/runtime')
    if expected is not None:need(lineage(r)==expected,name+' exact lineage/pose/H/valid count')
    if fixture is None:need(n==N and not bad,name+' sealed count')
    else:
        ids={i(x,'frame_id') for x in bad}
        expected_bad={j for window in fixture['windows'] for j in window['camera_ids_inside_gap']}
        need(expected_bad<=ids and all(x['reason']=='imu_discontinuity' for x in bad),name+' gap invalid frame decisions')
        need(int(m['imu_gaps_at_or_above_10ms'])>=len(fixture['windows']),name+' gap counter')
        need(any(x['phase']=='segment' for x in kept),name+' gap segment drain')
    frames={i(x,'output_index'):x for x in kept};exp=list(range(n))
    q=rows(p/'dmabuf_submit.csv');ret=rows(p/'dmabuf_return.csv');cap=rows(p/'dmabuf_capture.csv')
    need(list(frames)==exp and [i(x,'output_index') for x in q]==exp and sorted(i(x,'output_index') for x in ret)==exp and [i(x,'output_index') for x in cap]==exp,name+' encoder IDs')
    rets={i(x,'output_index'):x for x in ret};last={}
    for j,x in enumerate(q):
        f=frames[j];s=i(x,'slot');t=i(x,'submitted_ns');a=rets[j];c=cap[j]
        need(0<=s<4 and 1<=i(x,'busy_slots')<=4 and t==i(f,'submitted_ns') and (j==0 or t>=i(q[j-1],'submitted_ns')),name+' QBUF contract')
        need(i(a,'slot')==s and i(a,'returned_ns')-t==i(a,'buffer_return_ns')>=0,name+' return contract')
        need(t>=last.get(s,0),name+' premature slot reuse');last[s]=i(a,'returned_ns')
        need(i(c,'timestamp_us')==j//30*1000000+j%30*1000000//30 and i(c,'submitted_ns')==t and i(c,'capture_ns')-t==i(c,'submit_to_capture_ns')>=0 and i(c,'bytes')>0,name+' CAPTURE contract')
        need(0<=i(f,'valid_pixels')<=PIX,name+' valid pixel count range')
    path=p/'stabilized.h264';need(sum(i(x,'bytes') for x in cap)==path.stat().st_size,name+' bitstream bytes')
    enc=(p/'encoder.log').read_text();need('encoder_status=PASS' in enc and 'raw_slots=4 capture_slots=6' in enc and f'submitted={n} returned={n} encoded_packets={n}' in enc and 'drain_last=1' in enc,name+' encoder log')
    slots=sorted(last)
    if direct:
        g=rows(p/'gpu_direct.csv');need([i(x,'output_index') for x in g]==exp,name+' GPU IDs')
        for j,x in enumerate(g):
            f=frames[j];need(i(x,'slot')==i(q[j],'slot') and i(x,'frame_id')==i(f,'frame_id') and i(x,'valid_pixels')==i(f,'valid_pixels') and i(x,'ready_ns')<=i(q[j],'submitted_ns'),name+' GPU lineage')
            need(i(q[j],'copy_ns')==i(f,'readback_ns')==i(f,'compose_ns')==i(f,'i420_ns')==0 and i(x,'count_ns')>0,name+' direct path')
            need((i(x,'audit_read_ns')>0)==audit,name+' audit mapping scope')
        if audit:need(slots==[0,1,2,3],name+' all four slots audited')
    else:
        need(all(i(x,'copy_ns')>0 for x in q) and not (p/'gpu_direct.csv').exists(),name+' copy path')
        g=[]
    steady=[x for x in kept if i(x,'lookahead_sensor_ns')-i(x,'sensor_ns')>=470_000_000]
    if fixture is None:need(len(steady)==825,name+' steady count')
    # Gap audit timing is deliberately excluded. Its output indices can skip camera IDs.
    timing={};fps=None
    if not audit:
        ids={i(x,'output_index') for x in steady}
        intervals=[i(b,'submitted_ns')-i(a,'submitted_ns') for a,b in zip(steady,steady[1:]) if i(b,'frame_id')==i(a,'frame_id')+1]
        need(intervals and min(intervals)>=0 and statistics.mean(intervals)>0,name+' timing intervals')
        fps=1e9/statistics.mean(intervals)
        for k in ['rectify_ns','warp_ns','upload_ns','draw_ns','readback_ns','compose_ns','i420_ns','pipe_ns']:
            timing[k]=dist([i(x,k) for x in steady])
        timing['submit_interval']=dist(intervals)
        timing['outside_submit']=dist([i(x,'submitted_ns')-i(x,'latest_arrival_ns') for x in steady])
        timing['outside_capture']=dist([i(x,'capture_ns')-i(frames[i(x,'output_index')],'latest_arrival_ns') for x in cap if i(x,'output_index') in ids])
        timing['render_queue_wait']=dist([i(x,'render_start_ns')-i(x,'ready_ns') for x in steady])
        for data,k in [(q,'copy_ns'),(q,'slot_wait_ns'),(q,'qbuf_ns'),(ret,'buffer_return_ns'),(cap,'submit_to_capture_ns')]:timing[k]=dist([i(x,k) for x in data if i(x,'output_index') in ids])
        if direct:
            for k in ['input_upload_ns','mask_upload_ns','draw_ns','gpu_finish_ns','count_ns']:timing['gpu_'+k]=dist([i(x,k) for x in g if i(x,'output_index') in ids])
    result=dict(submitted=n,invalid_frames=len(bad),invalid_ids=[i(x,'frame_id') for x in bad],dropped=0,steady_frames=len(steady),fps=fps,cpu_one_core_pct=(m['cpu_self_ms']+m['cpu_children_ms'])*1e8/m['elapsed_ns'],self_rss_mib=m['peak_self_rss_kib']/1024,child_rss_mib=m['peak_child_rss_kib']/1024,render_queue_peak=m['render_queue_peak'],peak_busy_slots=max(i(x,'busy_slots') for x in q),slots_used=slots,partial_support_frames=sum(i(x,'valid_pixels')<PIX for x in kept),timing_ms=timing,h264_sha256=digest(path),runtime=m)
    if audit:
        for fn,sz in [('preencode.bgra',n*PIX*4),('valid.mask',n*PIX)]:
            f=p/fn;need(f.stat().st_size==sz,name+' '+fn+' size');result[fn+'_sha256']=digest(f)
    return result,lineage(r)

def therm():
    temp=subprocess.check_output(['vcgencmd','measure_temp'],text=True).strip()
    throttle=subprocess.check_output(['vcgencmd','get_throttled'],text=True).strip()
    return {'temp':temp,'throttled':throttle,'mask':int(throttle.split('=')[1],16)}

