#!/usr/bin/env python3
"""B3: regression of the already-passed B2B executable, no source changes."""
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

def make_gap_fixture(cap,out,profile):
    # read_replay uses capture.json for gyro bias only; leave that file untouched.
    # Preserve source clocks and IDs: removal creates real timestamp and ID holes.
    camera=rows(cap/'frames.csv');imu=rows(cap/'imu.csv')
    need(len(camera)==N and all(x['status']=='queued' for x in camera),'unexpected original camera ledger')
    # The sealed replay was verified gap-free in its active interval. Keep any
    # startup/tail records outside the injected windows exactly as recorded.
    need(all(i(b,'ready_ns')>i(a,'ready_ns') and i(b,'sample_id')>i(a,'sample_id') for a,b in zip(imu,imu[1:])),'original IMU ordering')
    offset=int(load(profile)['offset_ns']);first=i(camera[0],'sensor_ns')-offset
    windows=[(first+8_000_000_000,80_000_000),(first+18_000_000_000,150_000_000)]
    drop=set();details=[]
    for start,length in windows:
        end=start+length
        removed=[x for x in imu if start<=i(x,'ready_ns')<end]
        before=[x for x in imu if i(x,'ready_ns')<start];after=[x for x in imu if i(x,'ready_ns')>=end]
        need(removed and before and after,'gap fixture outside recorded support')
        prev,nxt=before[-1],after[0]
        need(all(x['status']=='queued' for x in [prev,*removed,nxt]),'gap window requires originally valid queued samples')
        dt=i(nxt,'ready_ns')-i(prev,'ready_ns');need(dt>=length,'gap too short')
        dropped_ids=[i(x,'sample_id') for x in removed];drop.update(dropped_ids)
        need(i(nxt,'sample_id')-i(prev,'sample_id')-1==len(removed),'unexpected fixture sample ordering')
        cam_ids=[i(x,'frame_id') for x in camera if i(prev,'ready_ns')+offset<i(x,'sensor_ns')<i(nxt,'ready_ns')+offset]
        need(cam_ids,'fixture gap covers no camera frames')
        details.append(dict(window_start_ready_ns=start,requested_gap_ms=length/1e6,actual_bracket_gap_ms=dt/1e6,removed_ids=dropped_ids,previous_sample=i(prev,'sample_id'),next_sample=i(nxt,'sample_id'),camera_ids_inside_gap=cam_ids))
    dest=out/'imu_gap.csv';writecsv(dest,[x for x in imu if i(x,'sample_id') not in drop])
    meta=dict(scope='Synthetic missing IMU samples in a COPY of sealed moving replay. Camera video, frames, bias JSON, offset and calibration unchanged; source IDs/timestamps retained. No claim of live IMU gap measurement.',source_imu_sha256=digest(cap/'imu.csv'),fixture_imu_sha256=digest(dest),original_rows=len(imu),remaining_rows=len(imu)-len(drop),removed_count=len(drop),offset_ns=offset,windows=details)
    save(out/'gap_fixture.json',meta);return dest,meta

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

def main():
    a=argparse.ArgumentParser(description=__doc__);home=Path.home()
    a.add_argument('--b2b',type=Path,default=home/'project16-exp/results/EXP05C1B2B/run_20261221_152847_xrQ6ZG')
    a.add_argument('--deploy',type=Path,default=home/'project16-xyz-cpp-crop-trial.qN3wlr')
    a.add_argument('--capture',type=Path,default=home/'project16-xyz-cpp/capture-v2-retry')
    a.add_argument('--repeats',type=int,default=3,choices=range(2,6))
    args=a.parse_args();base=args.b2b.resolve();dep=args.deploy.resolve();cap=args.capture.resolve();profile=dep/'source/configs/xyz-demo.json';c01=dep/'c01';binary=base/'dist/bin/xyz_stabilizer'
    results=home/'project16-exp/results/EXP05C1B3';results.mkdir(parents=True,exist_ok=True)
    out=Path(tempfile.mkdtemp(prefix='run_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_',dir=results))
    def log(*v):
        line=' '.join(map(str,v));print(line,flush=True)
        with (out/'summary.txt').open('a') as f:f.write(line+'\n')
    log('EXP05C1B3 |',datetime.now().astimezone().isoformat(),'|',out)
    result=dict(status='RUNNING',scope='B2B existing executable; repeated sealed 540p30 replays and two synthetic IMU gaps, stabilized unstamped only. Audit dumps excluded from performance. No live/paired/continuous soak/physical display claim. C02 unchanged.',base=str(base),runs={},pairs={},gap={},notes=[])
    rows_out=[];therms=[];cases=[];rc=1
    def persist():
        save(out/'verification.json',result)
        if rows_out:writecsv(out/'comparison.csv',rows_out)
        if cases:writecsv(out/'cases.csv',cases)
        if therms:writecsv(out/'thermal.csv',therms)
    def run(name,direct,audit,imu):
        before=therm();therms.append(dict(run=name,stage='before',**before));log('==========',name,'==========',before['temp'],before['throttled'])
        env=dict(os.environ,EVS_EXP05C1B1='1',EVS_EXP05C1B2B='1' if direct else '0',EGL_PLATFORM='surfaceless')
        env.pop('EVS_EXP05C1B2A',None)
        cmd=['timeout','--signal=INT','--kill-after=10s','300s',str(binary),'replay','--video',str(cap/'raw.mp4'),'--frames',str(cap/'frames.csv'),'--imu',str(imu),'--capture',str(cap/'capture.json'),'--profile',str(profile),'--c01',str(c01),'--layout','stabilized','--backend','v3d','--encoder','hardware','--i420','libyuv','--pace','realtime','--dump','yes' if audit else 'no','--stamp','no','--output',str(out/name)]
        save(out/(name+'.command.json'),{'argv':cmd,'env':{k:env[k] for k in ['EVS_EXP05C1B1','EVS_EXP05C1B2B','EGL_PLATFORM']}})
        with (out/(name+'.runtime.log')).open('w') as f:p=subprocess.run(cmd,env=env,stdout=f,stderr=subprocess.STDOUT)
        cases.append(dict(run=name,direct=int(direct),audit=int(audit),runtime_rc=p.returncode))
        log((out/(name+'.runtime.log')).read_text()[-5000:].strip())
        if (out/name/'encoder.log').exists():log((out/name/'encoder.log').read_text()[-5000:].strip())
        after=therm();therms.append(dict(run=name,stage='after',**after));log(after['temp'],after['throttled']);persist();need(p.returncode==0,name+' runtime failed')
    try:
        for cmd in ['ffmpeg','ffprobe','sha256sum','timeout','vcgencmd']:need(shutil.which(cmd),'missing command '+cmd)
        need(shutil.disk_usage(out).free>=6_000_000_000,'Need >=6 GB free for gap audit dumps')
        need(os.access(binary,os.X_OK),'B2B executable missing');need(Path('/dev/video11').exists(),'encoder device missing')
        if shutil.which('fuser'):need(subprocess.run(['fuser','/dev/video11'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode!=0,'Encoder is busy')
        old=load(base/'verification.json');need(old['status']=='PASS' and load(base/'audit_verification.json')['status']=='PASS','B2B not verified')
        need(all(v['exact_decoded_frames']==N for v in old['comparisons'].values()),'B2B previous exact decode gate')
        manifest(c01,C01_MAN,out/'calibration_check.log');manifest(cap,CAP_MAN,out/'capture_check.log')
        with (out/'b2b_provenance_check.log').open('w') as f:subprocess.run(['sha256sum','--strict','-c',str(base/'provenance.sha256')],stdout=f,stderr=subprocess.STDOUT,check=True)
        need(digest(profile)==digest(base/'direct_audit/profile.json'),'profile differs from B2B')
        ref=base/'direct_audit';need(digest(ref/'preencode.bgra')==BGRA and digest(ref/'valid.mask')==MASK,'B2B audit raw hashes')
        expected=lineage(rows(ref/'frames.csv'));need(len(expected)==N,'reference ledger count')
        known=old['runs']['r1_direct']['h264_sha256'];refh=base/'r1_direct/stabilized.h264';need(digest(refh)==known,'prior B2B benchmark bitstream changed')
        ref_hashes,ref_stream=decode_hashes(refh,out,'sealed_reference',N)
        result['reference']={'h264_sha256':known,'profile_sha256':digest(profile),'binary_sha256':digest(binary),'lineage_sha256':digest(ref/'frames.csv'),'source_capture_manifest':CAP_MAN,'c01_manifest':C01_MAN,'stream':ref_stream}
        shutil.copy2(Path(__file__),out/'exp05c1b3.py');shutil.copy2(base/'provenance.sha256',out/'b2b_provenance.sha256')
        with (out/'environment.txt').open('w') as f:
            f.write(os.uname().sysname+' '+os.uname().release+' '+os.uname().machine+'\n')
            for p in [Path('/proc/device-tree/model'),Path('/etc/os-release'),Path('/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor')]:
                if p.exists():f.write(str(p)+': '+p.read_text(errors='replace').strip('\0\n')+'\n')
        gapfile,fixture=make_gap_fixture(cap,out,profile);result['fixture']=fixture
        log('Provenance PASS; original inputs preserved. Gap fixture removed',fixture['removed_count'],'IMU rows.')
        for w in fixture['windows']:log('Gap',w['requested_gap_ms'],'ms requested,',round(w['actual_bracket_gap_ms'],3),'ms between retained samples; camera IDs',w['camera_ids_inside_gap'])
        # Run all timed cases before decoding so decode verification does not compete for resources.
        for rep in range(1,args.repeats+1):
            for direct in ([False,True] if rep%2 else [True,False]):run(f'r{rep}_'+('direct' if direct else 'copy'),direct,False,cap/'imu.csv')
        for rep in range(1,args.repeats+1):
            pair={}
            for direct in (False,True):
                mode='direct' if direct else 'copy';name=f'r{rep}_{mode}';x,_=inspect(out/name,direct,False,expected)
                hashes,stream=decode_hashes(out/name/'stabilized.h264',out,name,N);pair[mode]=hashes
                x['decoded_frames']=len(hashes);x['exact_decoded_vs_prior']=sum(a==b for a,b in zip(hashes,ref_hashes));x['stream']=stream
                result['runs'][name]=x
                t=x['timing_ms'];row=dict(run=name,mode=mode,fps=x['fps'],cpu_one_core_pct=x['cpu_one_core_pct'],rss_mib=x['self_rss_mib'],render_queue_peak=x['render_queue_peak'],peak_busy_slots=x['peak_busy_slots'],exact_decoded_vs_prior=x['exact_decoded_vs_prior'],count_readback_bytes=32640 if direct else 0)
                for k in ['outside_submit','outside_capture','submit_interval','warp_ns','rectify_ns','readback_ns','copy_ns','gpu_count_ns','submit_to_capture_ns','buffer_return_ns','render_queue_wait']:
                    for s in ['p50','p95','p99','max']:row[k+'_'+s+'_ms']=t.get(k,{}).get(s,'')
                rows_out.append(row);log(name,'FPS',round(x['fps'],3),'CPU',round(x['cpu_one_core_pct'],2),'CAP P95',round(t['outside_capture']['p95'],3),'ms; exact vs prior',x['exact_decoded_vs_prior'],'/',N);persist()
            count=sum(a==b for a,b in zip(pair['copy'],pair['direct']));result['pairs'][str(rep)]={'exact_decoded_frames':count,'total':N};log('Pair',rep,'exact decoded',count,'/',N)
        # Audit only: gaps can legitimately suppress unsupported frames; compare full decision ledgers.
        run('gap_copy_audit',False,True,gapfile);copy,lin=inspect(out/'gap_copy_audit',False,True,fixture=fixture)
        result['gap']['copy']=copy;persist()
        run('gap_direct_audit',True,True,gapfile);direct,_=inspect(out/'gap_direct_audit',True,True,lin,fixture)
        result['gap']['direct']=direct
        need(copy['submitted']==direct['submitted'] and copy['preencode.bgra_sha256']==direct['preencode.bgra_sha256'] and copy['valid.mask_sha256']==direct['valid.mask_sha256'],'gap actual DMA-BUF raw/mask parity')
        h1,s1=decode_hashes(out/'gap_copy_audit/stabilized.h264',out,'gap_copy_audit',copy['submitted']);h2,s2=decode_hashes(out/'gap_direct_audit/stabilized.h264',out,'gap_direct_audit',direct['submitted'])
        exact=sum(a==b for a,b in zip(h1,h2));result['gap']['comparison']={'lineage_exact':True,'preencode_exact':True,'mask_exact':True,'exact_decoded_frames':exact,'decoded_frames':len(h1),'copy_stream':s1,'direct_stream':s2};log('GAP AUDIT: invalid IDs',copy['invalid_ids'],'submitted',copy['submitted'],'raw/mask EXACT; decoded exact',exact,'/',len(h1))
        # Recheck input hashes after all workloads; nothing in the original experiment is overwritten.
        manifest(c01,C01_MAN,out/'calibration_after.log');manifest(cap,CAP_MAN,out/'capture_after.log')
        need(digest(gapfile)==fixture['fixture_imu_sha256'] and digest(binary)==result['reference']['binary_sha256'] and digest(profile)==result['reference']['profile_sha256'],'input changed during regression')
        aggregate={}
        for mode in ('copy','direct'):
            group=[x for x in rows_out if x['mode']==mode];aggregate[mode]={k:statistics.median(x[k] for x in group) for k in ['fps','cpu_one_core_pct','rss_mib','outside_submit_p95_ms','outside_capture_p95_ms','outside_capture_p99_ms','outside_capture_max_ms','submit_interval_p99_ms']}
        result['median_of_run_metrics']=aggregate
        result['improvement_pct']={k:100*(aggregate['copy'][k]-aggregate['direct'][k])/aggregate['copy'][k] for k in ['cpu_one_core_pct','outside_submit_p95_ms','outside_capture_p95_ms','outside_capture_p99_ms']}
        for k in aggregate['copy']:log(k,'copy',round(aggregate['copy'][k],4),'direct',round(aggregate['direct'][k],4))
        if not all(x['exact_decoded_vs_prior']==N for x in rows_out) or not all(x['exact_decoded_frames']==N for x in result['pairs'].values()) or exact!=len(h1):result['notes'].append('Decoded hashes differ: investigate encoder variability/quality before release. Not a proof of geometric error.')
        if not all(x['fps']>=29.7 for x in rows_out):result['notes'].append('Steady submission FPS below 29.7')
        if any(t['mask']!=0 for t in therms):result['notes'].append('Nonzero throttle/undervoltage flags (may include historical flags); review environment')
        if not all(aggregate['direct'][k]<aggregate['copy'][k] for k in ['cpu_one_core_pct','outside_capture_p95_ms']):result['notes'].append('Median CPU or outside-capture P95 benefit did not reproduce')
        for k,v in result['improvement_pct'].items():log('Reduction',k,round(v,3),'%')
        for note in result['notes']:log('REVIEW:',note)
        result['status']='REVIEW' if result['notes'] else 'PASS';rc=2 if result['notes'] else 0
    except Exception as e:
        result['status']='FAIL';result['error']=repr(e);log('FAIL:',repr(e));(out/'error.log').write_text(traceback.format_exc());rc=1
    finally:
        persist();log('Verification:',result['status']);log('Results:',out)
        report='# EXP05C.1b.3 - Regression\n\n'+result['scope']+'\n\nStatus: '+result['status']+'\n\nInput fixture removes IMU samples in two windows without changing original source, camera images or calibration. Unsupported gap frames must be identified by original pose logic; candidate must match Copy exactly. Repeated replays restart the process; not a continuous soak.\n\n'
        if 'median_of_run_metrics' in result:report+='## Median of per-run metrics (not pooled percentiles)\n\n```json\n'+json.dumps(result['median_of_run_metrics'],indent=2)+'\n```\n\n'
        if 'comparison' in result['gap']:report+='## Gap audit\n\n```json\n'+json.dumps(result['gap']['comparison'],indent=2)+'\n```\n\n'
        report+='Notes: '+('; '.join(result['notes']) or 'None')+'\n\nSee verification.json, comparison.csv, gap_fixture.json, cases.csv and thermal.csv.\n'
        if 'error' in result:report+='\nError: '+result['error']+'\n'
        (out/'EXP05C1B3.md').write_text(report)
        # Small evidence bundle; large raw dumps and videos remain on the Pi.
        bundle=out/'EXP05C1B3-evidence.zip'
        with zipfile.ZipFile(bundle,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
            for p in sorted(out.rglob('*')):
                if p.is_file() and p.suffix in {'.csv','.json','.md','.txt','.log','.sha256','.framehash','.py'} and p.stat().st_size<=20_000_000:
                    z.write(p,p.relative_to(out))
        log('Small evidence bundle:',bundle)
    return rc

if __name__=='__main__':raise SystemExit(main())
