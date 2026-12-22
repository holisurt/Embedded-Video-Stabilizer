#!/usr/bin/env python3
import os, shutil, subprocess, tempfile, traceback, zipfile, json, statistics, time, difflib
from pathlib import Path
from datetime import datetime
from b3_checks import need,digest,load,save,rows,writecsv,inspect,manifest,decode_hashes,therm,dist,C01_MAN,CAP_MAN,BGRA,MASK,PIX,N
from patch import patch
BAD=[240,241,242,540,541,542,543,544]
MAPS={'map1.bin':'6fde962cd9eebcb0e64d7ea164bb0cd2b7fcee39610560c760c20ec1c155f23b','map2.bin':'3033d0bd768c3f68a45cf4dc91c3946cb8ec6aacfbe7bb2aecda437d2d8bbb74','invalid.bin':'26471ea616dccd0780ca980388c0c54b2b0b20a9f4b5f35fcbd0e92b50e9c640'}
def source_hashes(p):
    return {str(f.relative_to(p)):digest(f) for f in sorted(p.rglob('*')) if f.is_file()}
def owner_check(p,mode):
    r=rows(p/'raw_ownership.csv'); ledger=rows(p/'frames.csv'); need([int(x['frame_id']) for x in r]==list(range(N)),p.name+' RAW source IDs')
    for x,f in zip(r,ledger):
        a,d,b,s=(int(x[k]) for k in ('allocation_ns','decode_ns','attach_ns','prepare_ns'))
        need(x['mode']==mode and int(x['direct_target'])==int(mode=='owned') and int(x['frame_bytes'])==PIX*4,p.name+' ownership path')
        need(min(a,d,b)>=0 and a+b==s and (mode!='clone' or a==0),p.name+' preparation accounting')
        need(x['frame_id']==f['frame_id'],p.name+' ownership lineage')
    g=rows(p/'gpu_direct.csv');need(g and all(int(x['rect_draw_ns'])>0 for x in g),p.name+' C2B GPU rectification not active')
    steady={x['frame_id'] for x in ledger if x['status']=='stabilized' and int(x['lookahead_sensor_ns'])-int(x['sensor_ns'])>=470000000}
    sample=[x for x in r if x['frame_id'] in steady];need(sample,p.name+' steady RAW timing')
    return {k:dist([int(x[k]) for x in sample]) for k in ('allocation_ns','decode_ns','attach_ns','prepare_ns')} | {'prepare_plus_decode_ns':dist([int(x['prepare_ns'])+int(x['decode_ns']) for x in sample])}
def main():
    home=Path.home(); results=home/'project16-exp/results';here=Path(__file__).resolve().parent
    base=results/'EXP05C2B/run_20261222_130315_ab33Xs';c=results/'EXP05C2C/run_20261222_132500_6pj16zkt';d=results/'EXP05C2D/run_20261222_134011_chheo2hf'
    dep=home/'project16-xyz-cpp-crop-trial.qN3wlr';profile=dep/'source/configs/xyz-demo.json';c01=dep/'c01';cap=home/'project16-xyz-cpp/capture-v2-retry';maps=base/'maps'
    parent=results/'EXP05C3A';parent.mkdir(parents=True,exist_ok=True);out=Path(tempfile.mkdtemp(prefix='run_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_',dir=parent));binary=out/'dist/bin/xyz_stabilizer'
    result={'status':'RUNNING','scope':'C2B GPU rectification clone vs decoder-owned cv::Mat move; replay only, no pool, same shader and encoder. Audits separate from timing; allocation + attach measured, excluding wait pacing.','runs':{},'cases':[],'thermal':[],'summary':{}}
    def log(*args):
        s=' '.join(map(str,args));print(s,flush=True)
        with (out/'summary.txt').open('a') as f:f.write(s+'\n')
    def persist():save(out/'verification.json',result)
    def command(args,name,env=None):
        p=out/name
        with p.open('w') as f:rc=subprocess.run([str(x) for x in args],env=env,stdout=f,stderr=subprocess.STDOUT).returncode
        if rc:log(p.read_text()[-7000:]);raise RuntimeError(f'{name} rc={rc}')
    def run(name,mode,pace,audit,gap=False):
        before=therm();result['thermal'].append(dict(run=name,stage='before',**before));log('==========',name,mode,pace,'audit='+str(audit),before,'==========')
        env=dict(os.environ,EVS_EXP05C1B1='1',EVS_EXP05C1B2B='1',EVS_EXP05C2B_MAPS=str(maps),EVS_EXP05C3A_OWNED='1' if mode=='owned' else '0',EGL_PLATFORM='surfaceless');env.pop('EVS_EXP05C1B2A',None)
        cmd=['timeout','--signal=INT','--kill-after=10s','300s',str(binary),'replay','--video',str(cap/'raw.mp4'),'--frames',str(cap/'frames.csv'),'--imu',str(d/'imu_gap.csv' if gap else cap/'imu.csv'),'--capture',str(cap/'capture.json'),'--profile',str(profile),'--c01',str(c01),'--layout','stabilized','--backend','v3d','--encoder','hardware','--i420','libyuv','--pace',pace,'--dump','yes' if audit else 'no','--stamp','no','--output',str(out/name)]
        save(out/(name+'.command.json'),{'argv':cmd,'env':{k:env[k] for k in ('EVS_EXP05C1B1','EVS_EXP05C1B2B','EVS_EXP05C2B_MAPS','EVS_EXP05C3A_OWNED','EGL_PLATFORM')}})
        start=time.monotonic();p=out/(name+'.runtime.log')
        with p.open('w') as f:rc=subprocess.run(cmd,env=env,stdout=f,stderr=subprocess.STDOUT).returncode
        result['cases'].append(dict(run=name,mode=mode,pace=pace,audit=audit,gap=gap,runtime_rc=rc,wall_s=time.monotonic()-start));log(p.read_text()[-5000:].strip());p=out/name/'encoder.log'
        if p.exists():log(p.read_text()[-5000:].strip())
        after=therm();result['thermal'].append(dict(run=name,stage='after',**after));persist();need(rc==0,name+' runtime failed')
    def verify(name,mode,audit,gap=False):
        p=out/name; ref,expected,hashes=refs[gap]; x,_=inspect(p,True,audit,expected,fixture if gap else None)
        need(x['invalid_ids']==(BAD if gap else []),name+' invalid frame IDs');x['raw_timing_ms']=owner_check(p,mode)
        if audit:
            for k in ('preencode.bgra_sha256','valid.mask_sha256'):need(x[k]==ref[k],name+' '+k)
        h,stream=decode_hashes(p/'stabilized.h264',out,name,832 if gap else N);need(h==hashes,name+' decoded frame hashes');x['exact_decoded']=len(h);x['stream']=stream
        if not audit:
            t=x['timing_ms'];ledger=rows(p/'frames.csv');steady=[f for f in ledger if int(f['lookahead_sensor_ns'])-int(f['sensor_ns'])>=470000000];frames={int(f['output_index']):f for f in steady};captures=rows(p/'dmabuf_capture.csv')
            t['arrival_capture']=dist([int(z['capture_ns'])-int(frames[int(z['output_index'])]['arrival_ns']) for z in captures if int(z['output_index']) in frames]);x['elapsed_fps']=N*1e9/x['runtime']['elapsed_ns'];x['capture_fps']=(N-1)*1e9/(int(captures[-1]['capture_ns'])-int(captures[0]['capture_ns']));x['warp_over_33ms_pct']=100*sum(int(f['warp_ns'])>1e9/30 for f in steady)/len(steady)
        x.update(mode=mode,audit=audit,gap=gap,pace=next(v['pace'] for v in result['cases'] if v['run']==name));result['runs'][name]=x;persist();log(name,'EXACT',x['exact_decoded'],'/',x['submitted'],'prepare P95',round(x['raw_timing_ms']['prepare_ns']['p95'],3),'ms', 'FPS',x['fps'])
    log('EXP05C3A |',datetime.now().astimezone().isoformat(),'|',out);rc=1
    try:
        for cmd in ('cmake','gcc','g++','ffmpeg','ffprobe','timeout','sha256sum','vcgencmd'):need(shutil.which(cmd),'missing '+cmd)
        need(shutil.disk_usage(out).free>=7_000_000_000,'Need >=7 GB for build and 2 raw/mask audits')
        need(Path('/dev/video11').exists(),'encoder missing')
        if shutil.which('fuser'):need(subprocess.run(['fuser','/dev/video11'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode!=0,'Encoder busy')
        for p in (base,c,d):need(load(p/'verification.json')['status']=='PASS',str(p)+' verification gate')
        need(load(base/'audit_verification.json')['status']=='PASS','C2B audit gate')
        command(['sha256sum','--strict','-c',base/'provenance.sha256'],'c2b_provenance_check.log');manifest(c01,C01_MAN,out/'calibration_check.log');manifest(cap,CAP_MAN,out/'capture_check.log')
        cr=load(c/'verification.json')['reference'];dr=load(d/'verification.json');need(digest(base/'dist/bin/xyz_stabilizer')==cr['binary_sha256']==dr['reference']['binary_sha256'],'C2B binary mismatch');need(digest(profile)==cr['profile_sha256']==dr['reference']['profile_sha256'],'profile mismatch')
        fixture=load(d/'gap_fixture.json');need(digest(d/'imu_gap.csv')==fixture['fixture_imu_sha256']==dr['reference']['gap_imu_sha256'] and digest(cap/'imu.csv')==fixture['source_imu_sha256'],'gap fixture mismatch')
        for f,h in MAPS.items():need(digest(maps/f)==h,'map mismatch '+f)
        refs={}
        for gap,p in ((False,base/'direct_audit'),(True,d/'gap_gpu_audit')):
            ref,expected=inspect(p,True,True,fixture=fixture if gap else None)
            if gap:
                for k in ('preencode.bgra_sha256','valid.mask_sha256','h264_sha256'):need(ref[k]==dr['runs']['gpu'][k],'C2D ref mismatch '+k)
            else:need(ref['preencode.bgra_sha256']==BGRA and ref['valid.mask_sha256']==MASK and ref['h264_sha256']==cr['audit_sha256'] and digest(p/'frames.csv')==cr['ledger_sha256'],'C2B reference mismatch')
            hashes,_=decode_hashes(p/'stabilized.h264',out,'ref_gap' if gap else 'ref_normal',832 if gap else N);refs[gap]=(ref,expected,hashes)
        for fn in ('exp05c3a.py','exp05c3a.sh','patch.py','b3_checks.py','README.md'):shutil.copy2(here/fn,out/fn)
        src=base/'source/native';dst=out/'source/native';original=source_hashes(src);save(out/'original_native_hashes.json',original);shutil.copytree(src,dst,symlinks=True);need(source_hashes(dst)==original,'copy mismatch')
        p=dst/'xyz/main.cpp';need(p.is_file() and not p.is_symlink(),'main.cpp is not regular file');old=p.read_text();new=patch(old);p.write_text(new);(out/'integration.patch').write_text(''.join(difflib.unified_diff(old.splitlines(True),new.splitlines(True),fromfile='C2B/xyz/main.cpp',tofile='C3A/xyz/main.cpp')))
        changed=source_hashes(dst);need(set(original)==set(changed) and [k for k in original if original[k]!=changed[k]]==['xyz/main.cpp'],'unexpected source changes');save(out/'patched_native_hashes.json',changed)
        sdk=Path(os.getenv('SDK',str(home/'project16-xyz-cpp/sdk/root')));need((sdk/'usr/include/opencv4').is_dir(),'SDK missing');multi=subprocess.check_output(['gcc','-print-multiarch'],text=True).strip();env=dict(os.environ,PKG_CONFIG_PATH=str(sdk/'usr/lib'/multi/'pkgconfig')+(':'+os.environ['PKG_CONFIG_PATH'] if os.environ.get('PKG_CONFIG_PATH') else ''),PKG_CONFIG_SYSROOT_DIR=str(sdk),EGL_PLATFORM='surfaceless')
        log('Provenance PASS; only xyz/main.cpp patched. SDK=',sdk)
        command(['cmake','-S',dst,'-B',out/'build','-DCMAKE_BUILD_TYPE=Release','-DEVS_BUILD_XYZ=ON','-DXYZ_WITH_CAMERA=ON','-DXYZ_OPENCV_SDK='+str(sdk),'-DEVS_TEST_SHADER_FAILURE=ON','-DBUILD_TESTING=ON','-DEVS_PBO_EXPERIMENT=OFF','-DEVS_SANITIZE=OFF'],'configure.log',env)
        command(['cmake','--build',out/'build','-j3'],'build.log',env);command(['ctest','--test-dir',out/'build','--output-on-failure'],'ctest.log',env);log((out/'ctest.log').read_text());command(['cmake','--install',out/'build','--prefix',out/'dist'],'install.log',env)
        result['reference']={'c2b_binary_sha256':cr['binary_sha256'],'new_binary_sha256':digest(binary),'profile_sha256':digest(profile),'maps':MAPS,'gap_imu_sha256':digest(d/'imu_gap.csv')};save(out/'dist_hashes.json',source_hashes(out/'dist'))
        for gap,name in ((False,'normal_owned_audit'),(True,'gap_owned_audit')):run(name,'owned','realtime',True,gap);verify(name,'owned',True,gap)
        log('Audit gate PASS: normal and gap output exact against C2B/C2D')
        for pace,prefix in (('realtime','rt'),('unpaced','max')):
            for rep in (1,2):
                for mode in (('clone','owned') if rep==1 else ('owned','clone')):run(f'{prefix}{rep}_{mode}',mode,pace,False)
        for case in result['cases']:
            if not case['audit']:verify(case['run'],case['mode'],False)
        for pace in ('realtime','unpaced'):
            group={}
            for mode in ('clone','owned'):
                rr=[x for x in result['runs'].values() if not x['audit'] and x['pace']==pace and x['mode']==mode]
                funcs={'fps':lambda x:x['fps'],'elapsed_fps':lambda x:x['elapsed_fps'],'capture_fps':lambda x:x['capture_fps'],'cpu_one_core_pct':lambda x:x['cpu_one_core_pct'],'self_rss_mib':lambda x:x['self_rss_mib'],'queue_peak':lambda x:x['render_queue_peak'],'warp_over_33ms_pct':lambda x:x['warp_over_33ms_pct']}
                for k in ('allocation_ns','decode_ns','attach_ns','prepare_ns','prepare_plus_decode_ns'):funcs[k+'_p95_ms']=lambda x,k=k:x['raw_timing_ms'][k]['p95']
                for k in ('warp_ns','outside_submit','outside_capture','arrival_capture','render_queue_wait','submit_interval'):funcs[k+'_p95_ms']=lambda x,k=k:x['timing_ms'][k]['p95']
                group[mode]={k:statistics.mean(fn(x) for x in rr) for k,fn in funcs.items()}
            result['summary'][pace]=group;log(pace,'mean of repeats',json.dumps(group,indent=2))
        manifest(c01,C01_MAN,out/'calibration_after.log');manifest(cap,CAP_MAN,out/'capture_after.log');need(source_hashes(src)==original and source_hashes(dst)==changed,'source changed during run');need(digest(binary)==result['reference']['new_binary_sha256'] and digest(base/'dist/bin/xyz_stabilizer')==cr['binary_sha256'],'binary changed');need(digest(profile)==cr['profile_sha256'] and digest(d/'imu_gap.csv')==fixture['fixture_imu_sha256'],'profile/fixture changed')
        for f,h in MAPS.items():need(digest(maps/f)==h,'map changed '+f)
        result['correctness']='PASS';stable=all(x['fps']>=29.7 and x['capture_fps']>=29.7 for x in result['runs'].values() if not x['audit'] and x['pace']=='realtime');clean=all(x['mask']==0 for x in result['thermal']);result['realtime_gate']='PASS' if stable else 'REVIEW';result['thermal_gate']='PASS' if clean else 'REVIEW';result['status']='PASS' if stable and clean else 'REVIEW';rc=0 if result['status']=='PASS' else 2
    except Exception as e:
        result['status']='FAIL';result['error']=repr(e);log('FAIL:',repr(e));(out/'error.log').write_text(traceback.format_exc())
    finally:
        persist()
        if result['cases']:writecsv(out/'cases.csv',result['cases'])
        if result['thermal']:writecsv(out/'thermal.csv',result['thermal'])
        if result['runs']:
            data=[]
            for name,x in result['runs'].items():
                row={k:x.get(k) for k in ('mode','pace','audit','gap','submitted','exact_decoded','fps','capture_fps','elapsed_fps','cpu_one_core_pct','self_rss_mib','render_queue_peak','warp_over_33ms_pct')};row['run']=name
                for k,v in x['raw_timing_ms'].items():row[k+'_p95_ms']=v['p95']
                for k in ('warp_ns','outside_submit','outside_capture','arrival_capture','render_queue_wait','submit_interval'):row[k+'_p95_ms']=x['timing_ms'].get(k,{}).get('p95')
                data.append(row)
            writecsv(out/'comparison.csv',data)
        (out/'EXP05C3A.md').write_text((here/'README.md').read_text()+'\n## Results\n\n```json\n'+json.dumps({'status':result['status'],'summary':result['summary'],'error':result.get('error')},indent=2)+'\n```\n')
        with zipfile.ZipFile(out/'EXP05C3A-evidence.zip','w',zipfile.ZIP_DEFLATED) as z:
            for p in out.rglob('*'):
                if p.is_file() and p.relative_to(out).parts[0] not in ('build','source','dist') and p.suffix in ('.csv','.json','.log','.txt','.md','.sha256','.framehash','.py','.sh','.patch') and p.stat().st_size<20_000_000:z.write(p,p.relative_to(out))
        log('Verification:',result['status']);log('Results:',out);log('Evidence:',out/'EXP05C3A-evidence.zip')
    return rc
if __name__=='__main__':raise SystemExit(main())
