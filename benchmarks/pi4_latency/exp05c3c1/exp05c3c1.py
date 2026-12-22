#!/usr/bin/env python3
"""Read-only reuse of C3B binaries, repeat matched replay profiling at two resolutions."""
import os
import sys
import statistics
import shutil
import subprocess
import tempfile
import traceback
import time
import zipfile
from datetime import datetime
from pathlib import Path
import b3_checks as ck
import profile_frames as pf

def hashes(p):
    return {str(f.relative_to(p)):ck.digest(f) for f in sorted(p.rglob('*')) if f.is_file()}

def main():
    home=Path.home()
    results=home/'project16-exp/results'
    c3b=results/'EXP05C3B/run_20261222_145008_vjz8myvo'
    c3a=results/'EXP05C3A/run_20261222_141109_txfu1bce'
    dep=home/'project16-xyz-cpp-crop-trial.qN3wlr'
    c01=dep/'c01'; cap=home/'project16-xyz-cpp/capture-v2-retry'
    profile=dep/'source/configs/xyz-demo.json'
    parent=results/'EXP05C3C1';parent.mkdir(parents=True,exist_ok=True)
    out=Path(tempfile.mkdtemp(prefix='run_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_',dir=parent))
    here=Path(__file__).resolve().parent
    R=dict(status='RUNNING',scope='Unchanged C3B CPU2/direct binaries; synthetic 720p and original 540p replay; post-run profiling, no new optimization; no real camera latency or calibration claim.',references={},runs={},cases=[],thermal=[],summary={})
    def log(*args):
        s=' '.join(map(str,args));print(s,flush=True)
        with (out/'summary.txt').open('a') as f:f.write(s+'\n')
    def persist():ck.save(out/'verification.json',R)
    def geom(w,h):
        ck.W=w;ck.H=h;ck.PIX=w*h
    def thermal(tag,stage):
        t=ck.therm();R['thermal'].append(dict(run=tag,stage=stage,**t));log(tag,stage,t)
    def hardware_info():
        lines=[]
        for cmd in (['uname','-a'],['ffmpeg','-version'],['vcgencmd','get_throttled']):
            lines.append(subprocess.check_output(cmd,text=True))
        for p in (Path('/proc/cpuinfo'),Path('/etc/os-release'),Path('/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor'),Path('/sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq')):
            if p.is_file():lines.append(str(p)+'\n'+p.read_text())
        (out/'system.txt').write_text('\n'.join(lines))
    log('EXP05C3C1 |',datetime.now().astimezone().isoformat(),'|',out)
    rc=1
    summaries=[]
    try:
        reps=int(os.environ.get('C3C1_REPEATS','3'));ck.need(reps in (1,2,3),'C3C1_REPEATS must be 1, 2, or 3')
        R['repeats']=reps
        for cmd in ('ffmpeg','ffprobe','timeout','sha256sum','vcgencmd'):
            ck.need(shutil.which(cmd),'missing tool '+cmd)
        ck.need(shutil.disk_usage(out).free>=2_000_000_000,'Need at least 2 GB free, preserve earlier evidence')
        ck.need(Path('/dev/video11').exists(),'hardware encoder missing')
        if shutil.which('fuser'):
            ck.need(subprocess.run(['fuser','/dev/video11'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode!=0,'encoder busy')
        for fn in ('exp05c3c1.py','exp05c3c1.sh','profile_frames.py','b3_checks.py','README.md'):
            shutil.copy2(here/fn,out/fn)
        hardware_info()
        v=ck.load(c3b/'verification.json');a=ck.load(c3a/'verification.json')
        ck.need(v['status']=='PASS' and v['correctness']=='PASS' and v['thermal_gate']=='PASS' and a['status']=='PASS','previous verification gate')
        ck.manifest(c01,ck.C01_MAN,out/'calibration_check.log')
        ck.manifest(cap,ck.CAP_MAN,out/'capture_check.log')
        inputs={str(cap/'raw.mp4'):v['references']['source_sha256'],str(c3b/'synthetic_720p.mp4'):v['references']['fixture_sha256'],
                str(profile):a['reference']['profile_sha256'],str(c3b/'synthetic_720p_profile.json'):v['references']['profile_720_sha256']}
        def check_inputs():
            for name,h in inputs.items():ck.need(ck.digest(name)==h,'input mismatch '+name)
        check_inputs()
        configs={'540p':(960,540,cap/'raw.mp4',profile),'720p':(1280,720,c3b/'synthetic_720p.mp4',c3b/'synthetic_720p_profile.json')}
        references={}; binaries={}
        for res,(w,h,video,prof) in configs.items():
            geom(w,h);d=c3b/res
            expected_dist=ck.load(d/'dist_hashes.json')
            ck.need(hashes(d/'dist')==expected_dist,res+' C3B dist checksum mismatch')
            ck.need(hashes(d/'source/native')==ck.load(d/'patched_native_hashes.json'),res+' C3B source mismatch')
            binary=d/'dist/bin/xyz_stabilizer'
            ck.need(binary.is_file() and os.access(binary,os.X_OK),res+' binary missing')
            tag=res+'_rt1_cpu2';p=c3b/tag
            old,line=ck.inspect(p,True,False)
            prev=v['runs'][tag]
            ck.need(prev['exact_decoded']==840 and old['h264_sha256']==prev['h264_sha256'] and old['runtime']['lookahead_frames']==15,tag+' previous verification mismatch')
            dec,stream=ck.decode_hashes(p/'stabilized.h264',out,'reference_'+res,840)
            references[res]=(line,dec,stream);binaries[res]=(binary,expected_dist)
            R['references'][res]=dict(binary_sha256=ck.digest(binary),h264_sha256=old['h264_sha256'],run=str(p),dist_hashes=expected_dist)
        R['references']['inputs']=inputs;R['references']['C3B_verification_sha256']=ck.digest(c3b/'verification.json')
        persist();log('Provenance PASS. Reusing exact CPU2 binaries and sealed references; no rebuild, no full image dumps.')
        env=dict(os.environ,EVS_EXP05C1B1='1',EVS_EXP05C1B2B='1',EVS_EXP05C2B_MAPS='',EVS_EXP05C3A_OWNED='0',EVS_C3B_THREADS='2',EGL_PLATFORM='surfaceless')
        env.pop('EVS_EXP05C1B2A',None)
        for rep in range(1,reps+1):
            for pace in ('realtime','unpaced'):
                order=list(configs)
                if (rep+(pace=='unpaced'))%2==0:order.reverse()
                for res in order:
                    w,h,video,prof=configs[res];geom(w,h);binary,_=binaries[res]
                    prefix='rt' if pace=='realtime' else 'max'
                    tag=f'{res}_{prefix}{rep}_cpu2';p=out/tag
                    cmd=['timeout','--signal=INT','--kill-after=10s','600s',str(binary),'replay','--video',str(video),'--frames',str(cap/'frames.csv'),'--imu',str(cap/'imu.csv'),'--capture',str(cap/'capture.json'),'--profile',str(prof),'--c01',str(c01),'--layout','stabilized','--backend','v3d','--encoder','hardware','--i420','libyuv','--pace',pace,'--dump','no','--stamp','no','--output',str(p)]
                    ck.save(out/(tag+'.command.json'),dict(argv=cmd,env={k:env[k] for k in ('EVS_EXP05C1B1','EVS_EXP05C1B2B','EVS_EXP05C2B_MAPS','EVS_EXP05C3A_OWNED','EVS_C3B_THREADS','EGL_PLATFORM')}))
                    thermal(tag,'before');log('==========',tag,pace,'==========')
                    start=time.monotonic()
                    with (out/(tag+'.runtime.log')).open('w') as f:
                        runtime_rc=subprocess.run(cmd,env=env,stdout=f,stderr=subprocess.STDOUT).returncode
                    wall=time.monotonic()-start
                    R['cases'].append(dict(run=tag,resolution=res,pace=pace,repeat=rep,runtime_rc=runtime_rc,wall_s=wall))
                    log((out/(tag+'.runtime.log')).read_text()[-3000:])
                    if (p/'encoder.log').exists():log((p/'encoder.log').read_text()[-4000:])
                    thermal(tag,'after');persist()
                    ck.need(runtime_rc==0,tag+' failed')
                    line,dec,refstream=references[res]
                    x,_=ck.inspect(p,True,False,line)
                    ck.need(x['runtime']['lookahead_frames']==15,tag+' lookahead')
                    enc=(p/'encoder.log').read_text()
                    ck.need(f'width={w} height={h} stride={w*4} sizeimage={w*h*4}' in enc and 'bitrate=2000000' in enc and 'gop=30' in enc and 'b_frames=0' in enc,tag+' encoder format')
                    decoded,stream=ck.decode_hashes(p/'stabilized.h264',out,tag,840)
                    ck.need(decoded==dec and stream==refstream,tag+' decoded pixels or stream format mismatch')
                    profiled=pf.build(p,w*h)
                    m=x['runtime'];elapsed=m['elapsed_ns'];cs=ck.rows(p/'dmabuf_capture.csv')
                    elapsed_fps=840*1e9/elapsed;capture_fps=839*1e9/(int(cs[-1]['capture_ns'])-int(cs[0]['capture_ns']))
                    row=dict(run=tag,resolution=res,pace=pace,repeat=rep,exact_decoded=840,
                        submit_fps=x['fps'],capture_fps=capture_fps,elapsed_fps=elapsed_fps,
                        headroom_pct=(elapsed_fps/30-1)*100,
                        cpu_one_core_pct=x['cpu_one_core_pct'],cpu_self_one_core_pct=m['cpu_self_ms']*1e8/elapsed,
                        cpu_children_one_core_pct=m['cpu_children_ms']*1e8/elapsed,
                        self_rss_mib=x['self_rss_mib'],child_rss_mib=x['child_rss_mib'],
                        queue_peak=x['render_queue_peak'],encoder_busy_peak=x['peak_busy_slots'],
                        queue_first100_p95_ms=profiled['queue_first100_p95_ms'],
                        queue_last100_p95_ms=profiled['queue_last100_p95_ms'],
                        arrival_drift_last_ms=profiled['arrival_drift_last_ms'],
                        capture_drift_last_ms=profiled['capture_drift_last_ms'])
                    for k,stat in profiled['stages'].items():
                        row[k+'_p95_ms']=stat['p95'];row[k+'_p99_ms']=stat['p99']
                        row[k+'_over_33ms_pct']=stat['over_33ms_pct']
                    summaries.append(row);R['runs'][tag]=dict(summary=row,profile=profiled,h264_sha256=x['h264_sha256'])
                    ck.save(p/'profile_summary.json',R['runs'][tag])
                    log(tag,'EXACT 840/840','elapsed FPS',round(elapsed_fps,3),'CPU',round(x['cpu_one_core_pct'],2),'outside CAP P95',round(row['outside_capture_p95_ms'],3),'queue P95',round(row['render_queue_wait_p95_ms'],3),'rectify P95',round(row['rectify_p95_ms'],3),'warp P95',round(row['warp_p95_ms'],3),'count P95',round(row['valid_count_p95_ms'],3))
                    persist()
        check_inputs()
        ck.manifest(c01,ck.C01_MAN,out/'calibration_after.log')
        ck.manifest(cap,ck.CAP_MAN,out/'capture_after.log')
        for res,(binary,dist) in binaries.items():
            ck.need(hashes(binary.parent.parent)==dist,res+' dist changed')
            ck.need(hashes(c3b/res/'source/native')==ck.load(c3b/res/'patched_native_hashes.json'),res+' source changed')
        aggregates=[]
        for res in configs:
            for pace in ('realtime','unpaced'):
                group=[x for x in summaries if x['resolution']==res and x['pace']==pace]
                ck.need(len(group)==reps,'missing cases')
                z=dict(resolution=res,pace=pace,repeats=reps)
                for k in group[0]:
                    if k not in ('run','resolution','pace','repeat','exact_decoded'):
                        z[k]=round(statistics.median(x[k] for x in group),4)
                z.update(elapsed_fps_min=min(x['elapsed_fps'] for x in group),elapsed_fps_max=max(x['elapsed_fps'] for x in group))
                aggregates.append(z)
                R['summary'][res+'_'+pace]=z
                log('========== MEDIAN',res,pace,'==========')
                for k in ('elapsed_fps','capture_fps','headroom_pct','cpu_one_core_pct','cpu_self_one_core_pct','cpu_children_one_core_pct','decode_read_p95_ms','rectify_p95_ms','producer_work_p95_ms','warp_p95_ms','warp_other_p95_ms','input_upload_p95_ms','mask_upload_p95_ms','gpu_finish_p95_ms','valid_count_p95_ms','render_service_p95_ms','render_queue_wait_p95_ms','queue_first100_p95_ms','queue_last100_p95_ms','outside_capture_p95_ms','arrival_capture_p95_ms','capture_drift_last_ms','render_service_over_33ms_pct'):
                    log(k,z[k])
        ck.writecsv(out/'median_summary.csv',aggregates)
        R['correctness']='PASS';R['thermal_gate']='PASS' if all(t['mask']==0 for t in R['thermal']) else 'REVIEW'
        R['status']='PASS' if R['thermal_gate']=='PASS' else 'REVIEW';rc=0 if R['status']=='PASS' else 2
        log('Performance is descriptive; PASS does not mean 720p live real-time.')
    except Exception as e:
        R['status']='FAIL';R['error']=repr(e);log('FAIL:',repr(e));(out/'error.log').write_text(traceback.format_exc())
    finally:
        persist()
        if summaries:ck.writecsv(out/'run_summary.csv',summaries)
        if R['cases']:ck.writecsv(out/'cases.csv',R['cases'])
        if R['thermal']:ck.writecsv(out/'thermal.csv',R['thermal'])
        log('Verification:',R['status']);log('Results:',out);log('Evidence:',out/'EXP05C3C1-evidence.zip')
        with zipfile.ZipFile(out/'EXP05C3C1-evidence.zip','w',zipfile.ZIP_DEFLATED) as z:
            for f in sorted(out.rglob('*')):
                if f.is_file() and f.suffix in ('.csv','.json','.log','.txt','.md','.framehash','.py','.sh') and f.stat().st_size<20_000_000:
                    z.write(f,f.relative_to(out))
    return rc
if __name__=='__main__':sys.exit(main())
