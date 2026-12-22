#!/usr/bin/env python3
import os, shutil, subprocess, tempfile, traceback, zipfile, json
from pathlib import Path
from datetime import datetime
from b3_checks import need, digest, load, save, rows, writecsv, lineage, inspect, manifest, decode_hashes, therm, C01_MAN, CAP_MAN, N

BAD=[240,241,242,540,541,542,543,544]
MAPS={'map1.bin':'6fde962cd9eebcb0e64d7ea164bb0cd2b7fcee39610560c760c20ec1c155f23b','map2.bin':'3033d0bd768c3f68a45cf4dc91c3946cb8ec6aacfbe7bb2aecda437d2d8bbb74','invalid.bin':'26471ea616dccd0780ca980388c0c54b2b0b20a9f4b5f35fcbd0e92b50e9c640'}

def fixture_check(cap, gapfile, fixture):
    need(digest(cap/'imu.csv')==fixture['source_imu_sha256'] and digest(gapfile)==fixture['fixture_imu_sha256'],'IMU hashes differ from B3')
    windows=fixture['windows']
    need([x['requested_gap_ms'] for x in windows]==[80,150],'unexpected gap windows')
    need(sorted(j for x in windows for j in x['camera_ids_inside_gap'])==BAD,'unexpected affected camera IDs')
    drop={j for x in windows for j in x['removed_ids']}
    original=rows(cap/'imu.csv'); modified=rows(gapfile)
    need(len(drop)==fixture['removed_count']==46 and len(original)-len(modified)==46,'gap row count')
    need(modified==[x for x in original if int(x['sample_id']) not in drop],'gap fixture modified retained IMU records')

def check_candidate(p, mode, expected, fixture, ref):
    x,_=inspect(p,True,True,expected,fixture)
    need(x['invalid_ids']==BAD and x['submitted']==832,'unexpected gap decisions '+p.name)
    for k in ('preencode.bgra_sha256','valid.mask_sha256'):
        need(x[k]==ref[k],p.name+' '+k+' mismatch vs B3')
    g=rows(p/'gpu_direct.csv')
    need(all((int(r['rect_draw_ns'])>0)==(mode=='gpu') for r in g),p.name+' wrong rectification path')
    return x

def main():
    home=Path.home();results=home/'project16-exp/results'
    b3=Path(os.getenv('PRE_B3',str(results/'EXP05C1B3/run_20261221_155927_ycjnenw0'))).resolve()
    base=Path(os.getenv('PRE_C2B',str(results/'EXP05C2B/run_20261222_130315_ab33Xs'))).resolve()
    c2c=Path(os.getenv('PRE_C2C',str(results/'EXP05C2C/run_20261222_132500_6pj16zkt'))).resolve()
    dep=home/'project16-xyz-cpp-crop-trial.qN3wlr';profile=dep/'source/configs/xyz-demo.json';c01=dep/'c01';cap=home/'project16-xyz-cpp/capture-v2-retry'
    binary=base/'dist/bin/xyz_stabilizer';maps=base/'maps';gapfile=b3/'imu_gap.csv'
    parent=results/'EXP05C2D';parent.mkdir(parents=True,exist_ok=True)
    out=Path(tempfile.mkdtemp(prefix='run_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_',dir=parent))
    result={'status':'RUNNING','scope':'C2B unchanged binary, two gap audits against B3 Direct. Reuse exact B3 fixture; 960x540 stabilized unstamped replay. Dump=yes correctness only; not a performance, live, paired or calibration validation test.','base':str(base),'b3':str(b3),'c2c':str(c2c),'runs':{},'cases':[],'thermal':[]}
    def log(*args):
        s=' '.join(map(str,args));print(s,flush=True)
        with (out/'summary.txt').open('a') as f:f.write(s+'\n')
    def persist():save(out/'verification.json',result)
    def run(mode):
        name='gap_'+mode+'_audit';before=therm();result['thermal'].append(dict(run=name,stage='before',**before));log('==========',name,before,'==========')
        env=dict(os.environ,EVS_EXP05C1B1='1',EVS_EXP05C1B2B='1',EVS_EXP05C2B_MAPS=str(maps) if mode=='gpu' else '',EGL_PLATFORM='surfaceless');env.pop('EVS_EXP05C1B2A',None)
        cmd=['timeout','--signal=INT','--kill-after=10s','300s',str(binary),'replay','--video',str(cap/'raw.mp4'),'--frames',str(cap/'frames.csv'),'--imu',str(gapfile),'--capture',str(cap/'capture.json'),'--profile',str(profile),'--c01',str(c01),'--layout','stabilized','--backend','v3d','--encoder','hardware','--i420','libyuv','--pace','realtime','--dump','yes','--stamp','no','--output',str(out/name)]
        save(out/(name+'.command.json'),{'argv':cmd,'env':{k:env[k] for k in ('EVS_EXP05C1B1','EVS_EXP05C1B2B','EVS_EXP05C2B_MAPS','EGL_PLATFORM')}})
        with (out/(name+'.runtime.log')).open('w') as f:rc=subprocess.run(cmd,env=env,stdout=f,stderr=subprocess.STDOUT).returncode
        result['cases'].append(dict(run=name,runtime_rc=rc));log((out/(name+'.runtime.log')).read_text()[-5000:].strip())
        if (out/name/'encoder.log').exists():log((out/name/'encoder.log').read_text()[-5000:].strip())
        after=therm();result['thermal'].append(dict(run=name,stage='after',**after));log(after);persist();need(rc==0,name+' runtime failed')
        return out/name
    log('EXP05C2D |',datetime.now().astimezone().isoformat(),'|',out);rc=1
    try:
        for cmd in ('ffmpeg','ffprobe','timeout','sha256sum','vcgencmd'):need(shutil.which(cmd),'missing '+cmd)
        need(shutil.disk_usage(out).free>=6_000_000_000,'Need >=6 GB free for two raw/mask audits')
        need(os.access(binary,os.X_OK) and Path('/dev/video11').exists(),'C2B binary or encoder missing')
        if shutil.which('fuser'):need(subprocess.run(['fuser','/dev/video11'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode!=0,'Encoder busy')
        old=load(b3/'verification.json');recent=load(c2c/'verification.json');need(old['status']==recent['status']==load(base/'verification.json')['status']==load(base/'audit_verification.json')['status']=='PASS','previous verification gate')
        fixture=load(b3/'gap_fixture.json');need(fixture==old['fixture'],'fixture metadata differs from B3 verification');fixture_check(cap,gapfile,fixture)
        manifest(c01,C01_MAN,out/'calibration_check.log');manifest(cap,CAP_MAN,out/'capture_check.log')
        with (out/'c2b_provenance_check.log').open('w') as f:subprocess.run(['sha256sum','--strict','-c',str(base/'provenance.sha256')],stdout=f,stderr=subprocess.STDOUT,check=True)
        need(digest(binary)==recent['reference']['binary_sha256'] and digest(profile)==recent['reference']['profile_sha256'],'C2C binary/profile identity')
        for fn,h in MAPS.items():need(digest(maps/fn)==h,'map hash '+fn)
        refp=b3/'gap_direct_audit';refold=old['gap']['direct'];ref,expected=inspect(refp,True,True,fixture=fixture)
        need(old['gap']['comparison']['exact_decoded_frames']==832 and ref['submitted']==832 and ref['invalid_ids']==BAD,'B3 gap gate')
        for k in ('preencode.bgra_sha256','valid.mask_sha256','h264_sha256'):need(ref[k]==refold[k],'B3 reference changed '+k)
        need(digest(profile)==digest(refp/'profile.json'),'gap reference profile mismatch')
        hashes,stream=decode_hashes(refp/'stabilized.h264',out,'b3_gap_reference',832)
        result['reference']={'binary_sha256':digest(binary),'profile_sha256':digest(profile),'gap_imu_sha256':digest(gapfile),'reference_ledger_sha256':digest(refp/'frames.csv'),'maps':MAPS,'gap':ref,'stream':stream}
        for fn in ('gap_fixture.json','imu_gap.csv'):shutil.copy2(b3/fn,out/fn)
        for fn in ('exp05c2d.py','b3_checks.py','exp05c2d.sh','README.md'):shutil.copy2(Path(__file__).with_name(fn),out/fn)
        log('Provenance PASS; reused B3 fixture (46 removed samples); expected invalid IDs',BAD)
        for mode in ('cpu','gpu'):
            p=run(mode);x=check_candidate(p,mode,expected,fixture,ref);h,s=decode_hashes(p/'stabilized.h264',out,p.name,832)
            x['exact_decoded_vs_b3']=sum(a==b for a,b in zip(h,hashes));x['stream']=s;result['runs'][mode]=x;persist()
            need(h==hashes,p.name+' decoded hash mismatch vs B3')
            log(p.name,'invalid IDs',x['invalid_ids'],'submitted',x['submitted'],'lineage/raw/mask EXACT; decoded EXACT',x['exact_decoded_vs_b3'],'/ 832; slots',x['slots_used'])
        manifest(c01,C01_MAN,out/'calibration_after.log');manifest(cap,CAP_MAN,out/'capture_after.log');fixture_check(cap,gapfile,fixture)
        need(digest(binary)==result['reference']['binary_sha256'] and digest(profile)==result['reference']['profile_sha256'],'binary/profile changed')
        for fn,h in MAPS.items():need(digest(maps/fn)==h,'map changed '+fn)
        result['correctness']='PASS';result['thermal_gate']='PASS' if all(x['mask']==0 for x in result['thermal']) else 'REVIEW';result['status']=result['thermal_gate'];rc=0 if result['status']=='PASS' else 2
    except Exception as e:
        result['status']='FAIL';result['error']=repr(e);log('FAIL:',repr(e));(out/'error.log').write_text(traceback.format_exc())
    finally:
        persist()
        if result['cases']:writecsv(out/'cases.csv',result['cases'])
        if result['thermal']:writecsv(out/'thermal.csv',result['thermal'])
        if result['runs']:
            writecsv(out/'comparison.csv',[dict(mode=k,submitted=x['submitted'],invalid_ids=' '.join(map(str,x['invalid_ids'])),dropped=x['dropped'],partial_support_frames=x['partial_support_frames'],exact_decoded_vs_b3=x['exact_decoded_vs_b3'],preencode_sha256=x['preencode.bgra_sha256'],mask_sha256=x['valid.mask_sha256'],peak_busy_slots=x['peak_busy_slots']) for k,x in result['runs'].items()])
        log('Verification:',result['status']);log('Results:',out)
        (out/'EXP05C2D.md').write_text(Path(__file__).with_name('README.md').read_text()+'\n## Result\n\n'+result['status']+'\n\n'+result.get('error','See verification.json and comparison.csv.')+'\n')
        bundle=out/'EXP05C2D-evidence.zip'
        with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED) as z:
            for p in sorted(out.rglob('*')):
                if p.is_file() and p.suffix in ('.csv','.json','.log','.txt','.md','.sha256','.framehash','.py','.sh') and p.stat().st_size<20_000_000:z.write(p,p.relative_to(out))
        log('Evidence:',bundle)
    return rc
if __name__=='__main__':raise SystemExit(main())
