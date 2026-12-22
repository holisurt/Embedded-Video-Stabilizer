#!/usr/bin/env python3
import csv,json,sys,subprocess,hashlib,statistics,math,re,os,time,shutil,zipfile,tempfile
from datetime import datetime
from pathlib import Path
import numpy as np
n=840; w=960; h=540; y=w*h; size=y*3//2
W,H,PIX=w,h,y
keys='frame_id sensor_ns observed_ns status reason phase output_index lookahead_sensor_ns lookahead_observed_ns valid_pixels qw qx qy qz sw sx sy sz h00 h01 h02 h10 h11 h12 h20 h21 h22'.split()
def rows(p):
    with p.open() as f: return list(csv.DictReader(f))
def lineage(p):return [[r[k] for k in keys] for r in rows(p/'frames.csv')]
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def dist(v):
    a=np.asarray(v,dtype=float)/1e6
    if len(a)==0 or not np.isfinite(a).all() or min(a)<0:raise ValueError('invalid timing')
    return {k:float(np.percentile(a,q)) for k,q in [('p50',50),('p95',95),('p99',99),('max',100)]}
def decode_hashes(p,out,name,n):
    stream=json.loads(subprocess.run(['ffprobe','-v','error','-f','h264','-select_streams','v:0','-show_entries','stream=codec_name,width,height,pix_fmt,color_range,color_space,color_transfer,color_primaries','-of','json',str(p)],capture_output=True,text=True,check=True,timeout=60).stdout)['streams'][0]
    must((stream['codec_name'],stream['width'],stream['height'])==('h264',W,H),'decoded stream format '+name)
    target=out/(name+'.framehash');log=out/(name+'.decode.log')
    with log.open('wb') as f:
        subprocess.run(['ffmpeg','-nostdin','-n','-v','error','-xerror','-hwaccel','none','-c:v','h264','-threads','2','-f','h264','-i',str(p),'-map','0:v:0','-an','-fps_mode','passthrough','-pix_fmt','yuv420p','-c:v','rawvideo','-threads:v','1','-f','framehash','-hash','sha256',str(target)],stderr=f,check=True,timeout=180)
    hashes=[]
    for line in target.read_text().splitlines():
        if not line or line.startswith('#'):continue
        parts=[v.strip() for v in line.split(',')]
        must(len(parts)==6 and int(parts[4])==PIX*3//2 and re.fullmatch('[0-9a-fA-F]{64}',parts[5]),'invalid framehash record '+name)
        hashes.append(parts[5].lower())
    must(len(hashes)==n,f'{name} decoded {len(hashes)}/{n}')
    return hashes,stream

def must(ok,msg):
    if not ok:raise ValueError(msg)

def inspect(name,direct,audit=False):
    p=root/name;m=json.loads((p/'metrics.json').read_text());r=rows(p/'frames.csv')
    must(lineage(p)==expected and len(r)==m['submitted_frames']==n and m['invalid_frames']==m['dropped_frames']==0 and 'V3D' in m['renderer'],name+' lineage/runtime')
    steady=[x for x in r if int(x['lookahead_sensor_ns'])-int(x['sensor_ns'])>=470_000_000];must(len(steady)==825,name+' steady count')
    ids={int(x['output_index']) for x in steady}; frames={int(x['output_index']):x for x in r}; ns=lambda a,k:int(a[k]); exp=list(range(n))
    q=rows(p/'dmabuf_submit.csv');ret=rows(p/'dmabuf_return.csv');cap=rows(p/'dmabuf_capture.csv')
    must(list(frames)==exp and [ns(x,'output_index') for x in q]==exp and sorted(ns(x,'output_index') for x in ret)==exp and [ns(x,'output_index') for x in cap]==exp,name+' encoder IDs')
    must([ns(x,'timestamp_us') for x in cap]==[i//30*1000000+i%30*1000000//30 for i in exp],name+' timestamps')
    for i,x in enumerate(q):must(ns(x,'submitted_ns')==ns(frames[i],'submitted_ns') and 0<=ns(x,'slot')<4 and 1<=ns(x,'busy_slots')<=4,name+' QBUF ledger')
    for i,x in enumerate(cap):must(ns(x,'submitted_ns')==ns(frames[i],'submitted_ns') and ns(x,'capture_ns')-ns(x,'submitted_ns')==ns(x,'submit_to_capture_ns')>=0 and ns(x,'bytes')>0,name+' CAP ledger')
    for x in ret:
        i=ns(x,'output_index');must(ns(x,'slot')==ns(q[i],'slot') and ns(x,'returned_ns')-ns(frames[i],'submitted_ns')==ns(x,'buffer_return_ns')>=0,name+' raw return ledger')
    path=p/'stabilized.h264';must(sum(ns(x,'bytes') for x in cap)==path.stat().st_size,name+' H264 bytes')
    must('encoder_status=PASS' in (p/'encoder.log').read_text(),name+' encoder status')
    t={k:dist([ns(x,k) for x in steady]) for k in ['rectify_ns','warp_ns','upload_ns','draw_ns','readback_ns','compose_ns','i420_ns','pipe_ns']}
    t['outside_lookahead_to_submit']=dist([ns(x,'submitted_ns')-ns(x,'latest_arrival_ns') for x in steady]);t['render_queue_wait']=dist([ns(x,'render_start_ns')-ns(x,'ready_ns') for x in steady])
    intervals=[ns(b,'submitted_ns')-ns(a,'submitted_ns') for a,b in zip(steady,steady[1:])];t['submit_interval']=dist(intervals)
    for data,k in [(q,'copy_ns'),(q,'slot_wait_ns'),(q,'qbuf_ns'),(ret,'buffer_return_ns'),(cap,'submit_to_capture_ns')]:t[k]=dist([ns(x,k) for x in data if ns(x,'output_index') in ids])
    t['outside_lookahead_to_capture']=dist([ns(x,'capture_ns')-ns(frames[ns(x,'output_index')],'latest_arrival_ns') for x in cap if ns(x,'output_index') in ids])
    slots=sorted({ns(x,'slot') for x in q});count_bytes=0
    if direct:
        g=rows(p/'gpu_direct.csv');must([ns(x,'output_index') for x in g]==exp,name+' GPU IDs')
        for i,x in enumerate(g):
            f=frames[i];must(ns(x,'slot')==ns(q[i],'slot') and ns(x,'frame_id')==ns(f,'frame_id') and ns(x,'valid_pixels')==ns(f,'valid_pixels') and ns(x,'ready_ns')<=ns(q[i],'submitted_ns'),name+' GPU lineage')
            must(ns(q[i],'copy_ns')==ns(f,'readback_ns')==ns(f,'compose_ns')==ns(f,'i420_ns')==0 and ns(x,'count_ns')>0,name+' direct path metrics')
            must((ns(x,'audit_read_ns')>0)==audit,name+' audit mapping scope')
        if audit:must(slots==[0,1,2,3],name+' audit must cover all 4 encoder slots')
        gpu_rect=name.endswith('_gpu') or name=='direct_audit'
        must(all((ns(x,'rect_draw_ns')>0)==gpu_rect for x in g),name+' rectification path')
        t['gpu_rect_draw_ns']=dist([ns(x,'rect_draw_ns') for x in g if ns(x,'output_index') in ids])
        t['arrival_to_capture']=dist([ns(x,'capture_ns')-ns(frames[ns(x,'output_index')],'arrival_ns') for x in cap if ns(x,'output_index') in ids])
        t['lookahead_hold']=dist([ns(x,'latest_arrival_ns')-ns(x,'arrival_ns') for x in steady])
        # Slot must not be reused before the prior OUTPUT DQBUF.
        byid={ns(x,'output_index'):x for x in ret};last={}
        for i,x in enumerate(q):
            slot=ns(x,'slot')
            if slot in last:must(ns(byid[last[slot]],'returned_ns')<=ns(x,'submitted_ns'),name+' slot reuse')
            last[slot]=i
        for k in ['input_upload_ns','mask_upload_ns','draw_ns','gpu_finish_ns','count_ns','audit_read_ns']:
            t['gpu_'+k]=dist([ns(x,k) for x in g if ns(x,'output_index') in ids])
        count_bytes=120*68*4
    else:
        must(all(ns(x,'copy_ns')>0 for x in q) and not (p/'gpu_direct.csv').exists(),name+' B1 copy path')
    fps=1e9/statistics.mean(intervals);cpu=(m['cpu_self_ms']+m['cpu_children_ms'])*1e8/m['elapsed_ns']
    hashes,stream=decode_hashes(path,root,name,n)
    must(hashes==reference_hashes,name+" decoded frame hash mismatch vs C2B audit")
    must(len(r)==840 and all(x["status"]=="stabilized" for x in r),name+" source decisions")
    must("drain_last=1" in (p/"encoder.log").read_text(),name+" drain")
    result={'timing_ms':t,'fps':fps,'steady_frames':len(steady),'decoded_frames':n,'cpu_one_core_process_tree_pct':cpu,'self_rss_mib':m['peak_self_rss_kib']/1024,'child_rss_mib':m['peak_child_rss_kib']/1024,'render_queue_peak':m['render_queue_peak'],'peak_busy_slots':max(ns(x,'busy_slots') for x in q),'slots_used':slots,'count_readback_bytes_per_frame':count_bytes,'stream':stream,'h264_sha256':digest(path),'runtime':m}
    result.update(exact_decoded_vs_c2b=n, elapsed_s=m['elapsed_ns']/1e9,
        elapsed_fps=n*1e9/m['elapsed_ns'], capture_fps=(n-1)*1e9/(ns(cap[-1],'capture_ns')-ns(cap[0],'capture_ns')),
        warp_over_33ms_pct=100*sum(ns(x,'warp_ns')>1e9/30 for x in steady)/len(steady),
        render_queue_depth_p95=float(np.percentile([ns(x,'render_queue_depth') for x in steady],95)))
    result['timing_ms']['queue_wait_first100']=dist([ns(x,'render_start_ns')-ns(x,'ready_ns') for x in steady[:100]])
    result['timing_ms']['queue_wait_last100']=dist([ns(x,'render_start_ns')-ns(x,'ready_ns') for x in steady[-100:]])
    print(name,'fps' ,round(fps,3),'outside-submit P95',round(t['outside_lookahead_to_submit']['p95'],3),'outside-capture P95',round(t['outside_lookahead_to_capture']['p95'],3),'CPU',round(cpu,2),flush=True)
    return result

def save(p,x):
    p.write_text(json.dumps(x,indent=2,allow_nan=False)+'\n')
def load(p):return json.loads(p.read_text())
def therm():
    return {k:subprocess.check_output(['vcgencmd',cmd],text=True).strip() for k,cmd in [('temp','measure_temp'),('throttled','get_throttled')]}
def main():
    global root,expected,reference_hashes
    home=Path.home();base=Path(os.getenv('PRE_C2B',str(home/'project16-exp/results/EXP05C2B/run_20261222_130315_ab33Xs'))).resolve()
    deploy=home/'project16-xyz-cpp-crop-trial.qN3wlr';profile=deploy/'source/configs/xyz-demo.json';c01=deploy/'c01';cap=home/'project16-xyz-cpp/capture-v2-retry';binary=base/'dist/bin/xyz_stabilizer';maps=base/'maps'
    parent=home/'project16-exp/results/EXP05C2C';parent.mkdir(parents=True,exist_ok=True)
    root=Path(tempfile.mkdtemp(prefix='run_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_',dir=parent))
    result={'status':'RUNNING','scope':'C2B unchanged executable: 3 paired realtime repeats and 2 paired unpaced repeats on sealed 840-frame replay. Unpaced measures offline throughput with backpressure; not GPU-only FPS or live latency. No dump, no network, no continuous soak.','base':str(base),'runs':{},'cases':[],'thermal':[],'summary':{}}
    def log(*args):
        s=' '.join(map(str,args));print(s,flush=True)
        with (root/'summary.txt').open('a') as f:f.write(s+'\n')
    def persist():save(root/'verification.json',result)
    def check_manifest(folder,seal):
        must(digest(folder/'SHA256SUMS')==seal,'manifest mismatch '+str(folder))
        with (root/(folder.name+'.check.log')).open('w') as f:subprocess.run(['sha256sum','--strict','-c','SHA256SUMS'],cwd=folder,stdout=f,stderr=subprocess.STDOUT,check=True)
    def run(name,pace,mode):
        before=therm();result['thermal'].append(dict(run=name,stage='before',**before));log('==========',name,pace,mode,before,'==========')
        env=dict(os.environ,EVS_EXP05C1B1='1',EVS_EXP05C1B2B='1',EVS_EXP05C2B_MAPS=str(maps) if mode=='gpu' else '',EGL_PLATFORM='surfaceless');env.pop('EVS_EXP05C1B2A',None)
        cmd=['timeout','--signal=INT','--kill-after=10s','300s',str(binary),'replay','--video',str(cap/'raw.mp4'),'--frames',str(cap/'frames.csv'),'--imu',str(cap/'imu.csv'),'--capture',str(cap/'capture.json'),'--profile',str(profile),'--c01',str(c01),'--layout','stabilized','--backend','v3d','--encoder','hardware','--i420','libyuv','--pace',pace,'--dump','no','--stamp','no','--output',str(root/name)]
        save(root/(name+'.command.json'),{'argv':cmd,'env':{k:env[k] for k in ('EVS_EXP05C1B1','EVS_EXP05C1B2B','EVS_EXP05C2B_MAPS','EGL_PLATFORM')}})
        t=time.monotonic()
        with (root/(name+'.runtime.log')).open('w') as f:rc=subprocess.run(cmd,env=env,stdout=f,stderr=subprocess.STDOUT).returncode
        wall=time.monotonic()-t
        result['cases'].append(dict(run=name,pace=pace,mode=mode,runtime_rc=rc,wall_s=wall))
        log((root/(name+'.runtime.log')).read_text()[-5000:].strip());p=root/name/'encoder.log'
        if p.exists():log(p.read_text()[-5000:].strip())
        after=therm();result['thermal'].append(dict(run=name,stage='after',**after));log(after);persist()
        must(rc==0,name+' runtime failed')
    def summarize():
        for pace in ('realtime','unpaced'):
            group={}
            for mode in ('cpu','gpu'):
                runs=[x for x in result['runs'].values() if x['pace']==pace and x['mode']==mode]
                if not runs:continue
                metrics={'submit_fps':lambda x:x['fps'],'capture_fps':lambda x:x['capture_fps'],'elapsed_fps':lambda x:x['elapsed_fps'],'cpu_one_core_pct':lambda x:x['cpu_one_core_process_tree_pct'],'self_rss_mib':lambda x:x['self_rss_mib'],'render_queue_peak':lambda x:x['render_queue_peak'],'warp_over_33ms_pct':lambda x:x['warp_over_33ms_pct'],'outside_capture_p95_ms':lambda x:x['timing_ms']['outside_lookahead_to_capture']['p95'],'arrival_capture_p95_ms':lambda x:x['timing_ms']['arrival_to_capture']['p95'],'warp_p95_ms':lambda x:x['timing_ms']['warp_ns']['p95'],'queue_wait_p95_ms':lambda x:x['timing_ms']['render_queue_wait']['p95'],'interval_p99_ms':lambda x:x['timing_ms']['submit_interval']['p99']}
                group[mode]={k:dict(median=statistics.median([fn(x) for x in runs]),min=min(fn(x) for x in runs),max=max(fn(x) for x in runs)) for k,fn in metrics.items()}
            result['summary'][pace]=group
        if all(k in result['summary']['unpaced'] for k in ('cpu','gpu')):
            result['headroom_pct_vs_30fps']={mode:100*(result['summary']['unpaced'][mode]['elapsed_fps']['median']/30-1) for mode in ('cpu','gpu')}
    log('EXP05C2C |',datetime.now().astimezone().isoformat(),'|',root)
    rc=1
    try:
        for cmd in ['ffmpeg','ffprobe','sha256sum','timeout','vcgencmd']:must(shutil.which(cmd),'missing '+cmd)
        must(shutil.disk_usage(root).free>=500_000_000,'Need >=500 MB free')
        must(os.access(binary,os.X_OK),'C2B binary missing');must(Path('/dev/video11').exists(),'encoder missing')
        if shutil.which('fuser'):must(subprocess.run(['fuser','/dev/video11'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode!=0,'Encoder busy')
        old=load(base/'verification.json');audit=load(base/'audit_verification.json');must(old['status']==audit['status']=='PASS','C2B verification gate')
        must(audit['comparisons']['audit']['exact_decoded_frames']==n,'C2B audit not exact')
        with (root/'c2b_provenance_check.log').open('w') as f:subprocess.run(['sha256sum','--strict','-c',str(base/'provenance.sha256')],stdout=f,stderr=subprocess.STDOUT,check=True)
        check_manifest(c01,'08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f');check_manifest(cap,'29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad')
        ref=base/'direct_audit';must(digest(profile)==digest(ref/'profile.json'),'profile mismatch');must(digest(ref/'stabilized.h264')==audit['audit']['h264_sha256'],'audit video changed')
        expected=lineage(ref);must(len(expected)==n,'reference lineage count');must(digest(ref/'preencode.bgra')=='b13e21c7581386624533c1c8b303411e5f5ca72b7d143a877b9deac43c2947c5','audit BGRA hash');must(digest(ref/'valid.mask')=='b27decd8027cb08e3e184b3accc8ac5a2908517ffef97e2ef1b275a80eb60fe9','audit mask hash')
        reference_hashes,stream=decode_hashes(ref/'stabilized.h264',root,'c2b_reference',n)
        result['reference']={'binary_sha256':digest(binary),'profile_sha256':digest(profile),'audit_sha256':digest(ref/'stabilized.h264'),'ledger_sha256':digest(ref/'frames.csv'),'stream':stream}
        for f in ('exp05c2c.py','exp05c2c.sh','README.md'):shutil.copy2(Path(__file__).parent/f,root/f)
        shutil.copy2(base/'provenance.sha256',root/'c2b_provenance.sha256')
        (root/'environment.txt').write_text(subprocess.check_output(['uname','-a'],text=True)+'\n'+subprocess.check_output(['vcgencmd','version'],text=True)+'\n'+Path('/etc/os-release').read_text())
        log('Provenance PASS; C2B binary and original inputs preserved.')
        for pace,count,prefix in [('realtime',3,'rt'),('unpaced',2,'max')]:
            for rep in range(1,count+1):
                for mode in (('cpu','gpu') if rep%2 else ('gpu','cpu')):run(f'{prefix}{rep}_{mode}',pace,mode)
        # Verify after all timed runs: software decoding must not compete with runtime.
        for c in result['cases']:
            name=c['run'];x=inspect(name,True);x.update(pace=c['pace'],mode=c['mode'],wall_s=c['wall_s']);result['runs'][name]=x;persist()
            log(name,'exact 840/840; elapsed FPS',round(x['elapsed_fps'],3),'capture FPS',round(x['capture_fps'],3),'warp >33.33ms %',round(x['warp_over_33ms_pct'],2))
        summarize()
        # Separate correctness from capacity. A low unpaced throughput is a finding, not a pixel mismatch.
        rt=[x for x in result['runs'].values() if x['pace']=='realtime'];stable=all(x['fps']>=29.7 and x['capture_fps']>=29.7 for x in rt)
        clean=all(int(t['throttled'].split('=')[1],16)==0 for t in result['thermal'])
        result['correctness']='PASS';result['realtime_30fps_gate']='PASS' if stable else 'REVIEW';result['thermal_gate']='PASS' if clean else 'REVIEW'
        result['status']='PASS' if stable and clean else 'REVIEW';rc=0 if result['status']=='PASS' else 2
    except Exception as e:
        result['status']='FAIL';result['error']=repr(e);log('FAIL:',repr(e))
    finally:
        persist()
        if result['runs']:
            data=[]
            for name,x in result['runs'].items():
                d=dict(run=name,pace=x['pace'],mode=x['mode'],fps=x['fps'],capture_fps=x['capture_fps'],elapsed_fps=x['elapsed_fps'],wall_s=x['wall_s'],cpu_one_core_pct=x['cpu_one_core_process_tree_pct'],self_rss_mib=x['self_rss_mib'],queue_peak=x['render_queue_peak'],queue_depth_p95=x['render_queue_depth_p95'],peak_busy_slots=x['peak_busy_slots'],warp_over_33ms_pct=x['warp_over_33ms_pct'],exact_decoded=x['exact_decoded_vs_c2b'])
                for k in ('outside_lookahead_to_submit','outside_lookahead_to_capture','arrival_to_capture','warp_ns','gpu_gpu_finish_ns','gpu_rect_draw_ns','gpu_count_ns','rectify_ns','submit_interval','render_queue_wait','queue_wait_first100','queue_wait_last100','lookahead_hold','submit_to_capture_ns'):
                    for q in ('p50','p95','p99','max'):d[k+'_'+q+'_ms']=x['timing_ms'][k][q]
                data.append(d)
            with (root/'comparison.csv').open('w',newline='') as f:wr=csv.DictWriter(f,fieldnames=list(data[0]));wr.writeheader();wr.writerows(data)
            for pace,group in result['summary'].items():
                log('==========',pace,'median of repeats ==========')
                for mode,g in group.items():log(mode,json.dumps({k:round(v['median'],3) for k,v in g.items()}))
            log('Unpaced offline headroom vs 30 FPS:',result.get('headroom_pct_vs_30fps',{}))
        readme=Path(__file__).with_name('README.md').read_text();(root/'EXP05C2C.md').write_text(readme+'\n## Results\n\n```json\n'+json.dumps({'status':result['status'],'summary':result['summary'],'headroom_pct_vs_30fps':result.get('headroom_pct_vs_30fps',{})},indent=2)+'\n```\n')
        bundle=root/'EXP05C2C-evidence.zip'
        with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED) as z:
            for p in root.rglob('*'):
                if p.is_file() and p.suffix in ('.csv','.json','.log','.txt','.md','.sha256','.framehash','.py','.sh'):z.write(p,p.relative_to(root))
        log('Verification:',result['status']);log('Results:',root);log('Evidence:',bundle)
    return rc
if __name__=='__main__':raise SystemExit(main())
