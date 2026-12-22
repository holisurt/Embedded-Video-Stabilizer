#!/usr/bin/env python3
import os, sys, json, shutil, subprocess, tempfile, time, traceback, zipfile, statistics, difflib
from pathlib import Path
from datetime import datetime
import b3_checks as ck
from patch import patch

MODES=[('cpu1',1,False),('cpu2',2,False),('cpu4',4,False),('gpu2_owned',2,True)]
N=840

def hashes(p):return {str(f.relative_to(p)):ck.digest(f) for f in sorted(p.rglob('*')) if f.is_file()}

def main():
    home=Path.home(); results=home/'project16-exp/results'; here=Path(__file__).resolve().parent
    base=results/'EXP05C3A/run_20261222_141109_txfu1bce'; c2b=results/'EXP05C2B/run_20261222_130315_ab33Xs'
    dep=home/'project16-xyz-cpp-crop-trial.qN3wlr'; profile=dep/'source/configs/xyz-demo.json'; c01=dep/'c01'; cap=home/'project16-xyz-cpp/capture-v2-retry'
    parent=results/'EXP05C3B';parent.mkdir(parents=True,exist_ok=True);out=Path(tempfile.mkdtemp(prefix='run_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_',dir=parent))
    R={'status':'RUNNING','scope':'Synthetic 720p resized replay feasibility only; no new camera calibration, no live, no paired, fixed 2 Mbps, no algorithm changes. 540p original H264 vs 720p re-encoded fixture, within-resolution comparisons primary.','cases':[],'runs':{},'thermal':[],'summary':{},'references':{}}
    def log(*args):
        s=' '.join(map(str,args));print(s,flush=True)
        with (out/'summary.txt').open('a') as f:f.write(s+'\n')
    def persist():ck.save(out/'verification.json',R)
    def command(args,logfile,env=None,timeout=900):
        with (out/logfile).open('w') as f:rc=subprocess.run([str(x) for x in args],stdout=f,stderr=subprocess.STDOUT,env=env,timeout=timeout).returncode
        if rc:log((out/logfile).read_text()[-9000:]);raise RuntimeError(f'{logfile}: rc={rc}')
    def thermal(name,stage):
        t=ck.therm();R['thermal'].append(dict(run=name,stage=stage,**t));log(name,stage,t)
    def geometry(w,h):ck.W=w;ck.H=h;ck.PIX=w*h
    def video_check(video,w,h):
        s=json.loads(subprocess.check_output(['ffprobe','-v','error','-count_frames','-select_streams','v:0','-show_entries','stream=codec_name,width,height,avg_frame_rate,nb_read_frames,pix_fmt','-of','json',str(video)],text=True,timeout=120))['streams'][0]
        ck.need((s['width'],s['height'],s['avg_frame_rate'],int(s['nb_read_frames']))==(w,h,'30/1',N),'fixture video geometry/count');return s
    def run(res,w,h,name,threads,gpu,pace,audit,video,prof,maps,binary,expected=None,decoded_ref=None,raw_ref=None):
        geometry(w,h);tag=f'{res}_{name}';p=out/tag;thermal(tag,'before')
        env=dict(os.environ,EVS_EXP05C1B1='1',EVS_EXP05C1B2B='1',EVS_EXP05C2B_MAPS=str(maps) if gpu else '',EVS_EXP05C3A_OWNED='1' if gpu else '0',EVS_C3B_THREADS=str(threads),EGL_PLATFORM='surfaceless');env.pop('EVS_EXP05C1B2A',None)
        cmd=['timeout','--signal=INT','--kill-after=10s','600s',str(binary),'replay','--video',str(video),'--frames',str(cap/'frames.csv'),'--imu',str(cap/'imu.csv'),'--capture',str(cap/'capture.json'),'--profile',str(prof),'--c01',str(c01),'--layout','stabilized','--backend','v3d','--encoder','hardware','--i420','libyuv','--pace',pace,'--dump','yes' if audit else 'no','--stamp','no','--output',str(p)]
        ck.save(out/(tag+'.command.json'),{'argv':cmd,'env':{k:env[k] for k in ('EVS_EXP05C1B1','EVS_EXP05C1B2B','EVS_EXP05C2B_MAPS','EVS_EXP05C3A_OWNED','EVS_C3B_THREADS','EGL_PLATFORM')}})
        log('==========',tag,pace,'threads',threads,'GPU rect',gpu,'audit',audit,'==========');start=time.monotonic()
        with (out/(tag+'.runtime.log')).open('w') as f:rc=subprocess.run(cmd,env=env,stdout=f,stderr=subprocess.STDOUT).returncode
        wall=time.monotonic()-start;R['cases'].append(dict(run=tag,resolution=res,threads=threads,gpu=gpu,pace=pace,audit=audit,runtime_rc=rc,wall_s=wall));log((out/(tag+'.runtime.log')).read_text()[-6000:]);
        if (p/'encoder.log').exists():log((p/'encoder.log').read_text()[-5000:])
        thermal(tag,'after');persist();ck.need(rc==0,tag+' runtime failure')
        x,lineage=ck.inspect(p,True,audit,expected);g=ck.rows(p/'gpu_direct.csv');o=ck.rows(p/'raw_ownership.csv')
        ck.need(all((int(z['rect_draw_ns'])>0)==gpu for z in g),tag+' rectification path')
        ck.need(len(o)==N and [int(z['frame_id']) for z in o]==list(range(N)) and all(z['mode']==('owned' if gpu else 'cpu') and int(z['frame_bytes'])==w*h*4 and int(z['direct_target'])==int(gpu) for z in o),tag+' RAW ownership')
        enc=(p/'encoder.log').read_text();ck.need(f'width={w} height={h} stride={w*4} sizeimage={w*h*4}' in enc and 'bitrate=2000000' in enc,tag+' encoder geometry/bitrate')
        if audit and raw_ref:
            for k in ('preencode.bgra_sha256','valid.mask_sha256'):ck.need(x[k]==raw_ref[k],tag+' '+k+' mismatch')
        decoded,stream=ck.decode_hashes(p/'stabilized.h264',out,tag,N)
        if decoded_ref is not None:ck.need(decoded==decoded_ref,tag+' decoded pixel mismatch')
        x.update(resolution=res,threads=threads,gpu=gpu,pace=pace,audit=audit,exact_decoded=N if decoded_ref is not None else None,stream=stream,wall_s=wall)
        if not audit:
            ledger=ck.rows(p/'frames.csv');steady=[f for f in ledger if f['status']=='stabilized' and int(f['lookahead_sensor_ns'])-int(f['sensor_ns'])>=470000000];fs={int(f['output_index']):f for f in steady};cs=ck.rows(p/'dmabuf_capture.csv');qwait=[int(f['render_start_ns'])-int(f['ready_ns']) for f in steady]
            x['elapsed_fps']=N*1e9/x['runtime']['elapsed_ns'];x['capture_fps']=(N-1)*1e9/(int(cs[-1]['capture_ns'])-int(cs[0]['capture_ns']));x['headroom_pct']=100*(x['elapsed_fps']/30-1);x['timing_ms']['arrival_capture']=ck.dist([int(z['capture_ns'])-int(fs[int(z['output_index'])]['arrival_ns']) for z in cs if int(z['output_index']) in fs]);x['queue_first100_p95_ms']=ck.dist(qwait[:100])['p95'];x['queue_last100_p95_ms']=ck.dist(qwait[-100:])['p95'];x['warp_over_33ms_pct']=100*sum(int(f['warp_ns'])>1e9/30 for f in steady)/len(steady)
            x['pacing_screen']=(x['fps']>=29.7 and x['capture_fps']>=29.7) if pace=='realtime' else None
            log(tag,'submit FPS',round(x['fps'],3),'elapsed FPS',round(x['elapsed_fps'],3),'capture FPS',round(x['capture_fps'],3),'CPU',round(x['cpu_one_core_pct'],2),'warp P95',round(x['timing_ms']['warp_ns']['p95'],3),'queue P95',round(x['timing_ms']['render_queue_wait']['p95'],3),'arrival P95',round(x['timing_ms']['arrival_capture']['p95'],3),'EXACT',x['exact_decoded'])
        else:log(tag,'audit',x['submitted'],'frames', 'EXACT vs reference' if decoded_ref is not None else 'new reference',x['preencode.bgra_sha256'],x['valid.mask_sha256'])
        R['runs'][tag]=x;persist();return x,lineage,decoded
    rc=1;log('EXP05C3B |',datetime.now().astimezone().isoformat(),'|',out)
    try:
        reps=int(os.environ.get('C3B_REPEATS','1'));ck.need(reps in (1,2,3),'C3B_REPEATS must be 1,2,3');R['repeats']=reps
        for cmd in ('cmake','gcc','g++','ffmpeg','ffprobe','timeout','sha256sum','vcgencmd'):ck.need(shutil.which(cmd),'missing '+cmd)
        ck.need(shutil.disk_usage(out).free>=12_000_000_000,'Need >=12 GB free for two 720p audit dumps and builds; do not delete old evidence blindly')
        ck.need(Path('/dev/video11').exists(),'hardware encoder missing')
        if shutil.which('fuser'):ck.need(subprocess.run(['fuser','/dev/video11'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode!=0,'encoder busy')
        v=ck.load(base/'verification.json');ck.need(v['status']=='PASS','C3A gate');ck.need(ck.load(c2b/'verification.json')['status']=='PASS','C2B gate');ck.need(ck.digest(base/'dist/bin/xyz_stabilizer')==v['reference']['new_binary_sha256'],'C3A binary mismatch');ck.need(ck.digest(profile)==v['reference']['profile_sha256'],'profile mismatch')
        ck.manifest(c01,ck.C01_MAN,out/'calibration_check.log');ck.manifest(cap,ck.CAP_MAN,out/'capture_check.log');src=base/'source/native';original=hashes(src);ck.need(original==ck.load(base/'patched_native_hashes.json'),'C3A source mismatch');ck.save(out/'original_native_hashes.json',original)
        maps540=c2b/'maps';ck.need({f:ck.digest(maps540/f) for f in v['reference']['maps']}==v['reference']['maps'],'540 maps mismatch')
        geometry(960,540);reference=base/'normal_owned_audit';ref540,line540=ck.inspect(reference,True,True);ck.need(ref540['preencode.bgra_sha256']==ck.BGRA and ref540['valid.mask_sha256']==ck.MASK,'540 reference raw/mask');ck.need(ref540['h264_sha256']==v['runs']['normal_owned_audit']['h264_sha256'],'540 reference stream');dec540,_=ck.decode_hashes(reference/'stabilized.h264',out,'ref540',N)
        sdk=Path(os.environ.get('SDK',str(home/'project16-xyz-cpp/sdk/root')));ck.need((sdk/'usr/include/opencv4').is_dir(),'SDK missing');arch=subprocess.check_output(['gcc','-print-multiarch'],text=True).strip();env=dict(os.environ,PKG_CONFIG_PATH=str(sdk/'usr/lib'/arch/'pkgconfig')+(':'+os.environ['PKG_CONFIG_PATH'] if os.environ.get('PKG_CONFIG_PATH') else ''),PKG_CONFIG_SYSROOT_DIR=str(sdk),EGL_PLATFORM='surfaceless')
        for fn in ('exp05c3b.py','exp05c3b.sh','patch.py','maps.cpp','b3_checks.py','README.md'):shutil.copy2(here/fn,out/fn)
        # Encode only once, outside timed runs. Preserve original 840 frame timestamps/IMU for replay.
        video720=out/'synthetic_720p.mp4';prof720=out/'synthetic_720p_profile.json';p=ck.load(profile);p['image_size']=[1280,720];ck.save(prof720,p)
        log('Provenance PASS; preparing synthetic 720p video and maps outside measurement')
        command(['ffmpeg','-nostdin','-n','-v','error','-xerror','-threads','2','-i',cap/'raw.mp4','-map','0:v:0','-an','-vf','scale=1280:720:flags=bilinear','-filter_threads','2','-fps_mode','passthrough','-c:v','libx264','-threads','2','-preset','veryfast','-crf','18','-pix_fmt','yuv420p',video720],'fixture_encode.log')
        s540=video_check(cap/'raw.mp4',960,540);s720=video_check(video720,1280,720)
        calibration=ck.load(c01/'intrinsics.json');K=calibration['K'];D=calibration['D'];(out/'calibration_original.txt').write_text(' '.join(format(float(z),'.17g') for z in [x for row in K for x in row]+D)+'\n');s=4/3;Knew=[[s*K[0][j]+((s-1)/2)*K[2][j] for j in range(3)],[s*K[1][j]+((s-1)/2)*K[2][j] for j in range(3)],K[2]]
        render=(src/'xyz/render.cpp').read_text();frag=render[render.index('Rectifier::Rectifier(const Profile &profile)'):render.index('bool Rectifier::fully_supported')];(out/'original_rectifier.inc').write_text(frag)
        maps720=out/'maps720';maps720.mkdir();command(['g++','-std=c++17','-O2','-I'+str(sdk/'usr/include'),'-isystem',sdk/'usr/include/opencv4','-isystem',sdk/'usr/include'/arch/'opencv4',out/'maps.cpp','-L'+str(sdk/'usr/lib'/arch),'-Wl,-rpath-link,'+str(sdk/'usr/lib'/arch),'-lopencv_calib3d','-lopencv_imgproc','-lopencv_core','-o',out/'maps_generator'],'maps_build.log',env);command([out/'maps_generator',out/'calibration_original.txt',maps720],'maps_generate.log',env);log((out/'maps_generate.log').read_text().strip())
        for f,b in [('map1.bin',4),('map2.bin',2),('invalid.bin',1)]:ck.need((maps720/f).stat().st_size==1280*720*b,'720 map size '+f)
        R['references']={'source_sha256':ck.digest(cap/'raw.mp4'),'fixture_sha256':ck.digest(video720),'source_stream':s540,'fixture_stream':s720,'profile_720_sha256':ck.digest(prof720),'K_original':K,'K_scaled':Knew,'D':D,'maps720':hashes(maps720),'maps540':v['reference']['maps'],'C3A_binary_sha256':v['reference']['new_binary_sha256']};persist()
        configs=[('540p',960,540,cap/'raw.mp4',profile,maps540),('720p',1280,720,video720,prof720,maps720)]
        for res,w,h,video,prof,maps in configs:
            d=out/res;d.mkdir();dst=d/'source/native';shutil.copytree(src,dst,symlinks=True);ck.need(hashes(dst)==original,'source copy');patch(dst,w,h);after=hashes(dst);changed=[k for k in original if original[k]!=after[k]];expected_changes={'xyz/main.cpp'} if w==960 else {'xyz/main.cpp','xyz/pose.hpp','xyz/io.cpp','direct_impl.hpp','xyz/dmabuf_encoder.hpp'};ck.need(set(changed)==expected_changes and set(after)==set(original),'unexpected changes '+str(changed));ck.save(d/'patched_native_hashes.json',after);(d/'integration.patch').write_text(''.join(''.join(difflib.unified_diff((src/k).read_text().splitlines(True),(dst/k).read_text().splitlines(True),fromfile='C3A/'+k,tofile=res+'/'+k)) for k in changed))
            log('Building',res,'changed',changed);command(['cmake','-S',dst,'-B',d/'build','-DCMAKE_BUILD_TYPE=Release','-DEVS_BUILD_XYZ=ON','-DXYZ_WITH_CAMERA=ON','-DXYZ_OPENCV_SDK='+str(sdk),'-DEVS_TEST_SHADER_FAILURE=ON','-DBUILD_TESTING='+('ON' if w==960 else 'OFF'),'-DEVS_PBO_EXPERIMENT=OFF','-DEVS_SANITIZE=OFF'],res+'/configure.log',env);command(['cmake','--build',d/'build','-j3'],res+'/build.log',env)
            if w==960:command(['ctest','--test-dir',d/'build','--output-on-failure'],res+'/ctest.log',env);log((d/'ctest.log').read_text())
            command(['cmake','--install',d/'build','--prefix',d/'dist'],res+'/install.log',env);binary=d/'dist/bin/xyz_stabilizer';ck.save(d/'dist_hashes.json',hashes(d/'dist'))
            if w==960:line,dec=line540,dec540
            else:
                a,line,dec=run(res,w,h,'cpu2_audit',2,False,'realtime',True,video,prof,maps,binary)
                run(res,w,h,'gpu2_owned_audit',2,True,'realtime',True,video,prof,maps,binary,line,dec,a);log('720p exact CPU/GPU audit gate PASS (synthetic fixture only)')
            for rep in range(1,reps+1):
                for pace,prefix in [('realtime','rt'),('unpaced','max')]:
                    order=MODES if (rep+(pace=='unpaced'))%2 else list(reversed(MODES))
                    for name,threads,gpu in order:run(res,w,h,f'{prefix}{rep}_{name}',threads,gpu,pace,False,video,prof,maps,binary,line,dec)
            ck.need(hashes(dst)==after,'patched source changed')
        ck.manifest(c01,ck.C01_MAN,out/'calibration_after.log');ck.manifest(cap,ck.CAP_MAN,out/'capture_after.log');ck.need(hashes(src)==original,'C3A source modified');ck.need(ck.digest(profile)==v['reference']['profile_sha256'] and ck.digest(video720)==R['references']['fixture_sha256'] and hashes(maps720)==R['references']['maps720'],'fixture changed')
        for res,*_ in configs:
            R['summary'][res]={}
            for name,threads,gpu in MODES:
                R['summary'][res][name]={}
                for pace in ('realtime','unpaced'):
                    rr=[x for x in R['runs'].values() if not x['audit'] and x['resolution']==res and x['threads']==threads and x['gpu']==gpu and x['pace']==pace];ck.need(len(rr)==reps,'missing repeats')
                    fields=['fps','capture_fps','elapsed_fps','cpu_one_core_pct','self_rss_mib','render_queue_peak','warp_over_33ms_pct','headroom_pct','queue_first100_p95_ms','queue_last100_p95_ms'];z={k:round(statistics.mean(x[k] for x in rr),4) for k in fields}
                    for k in ('rectify_ns','warp_ns','outside_submit','outside_capture','arrival_capture','render_queue_wait','submit_interval','gpu_gpu_finish_ns','gpu_count_ns','submit_to_capture_ns'):z[k+'_p95_ms']=round(statistics.mean(x['timing_ms'][k]['p95'] for x in rr),4)
                    if pace=='realtime':z['pacing_screen']=all(x['pacing_screen'] for x in rr)
                    R['summary'][res][name][pace]=z
            log(res,'summary',json.dumps(R['summary'][res],indent=2))
        R['correctness']='PASS';R['thermal_gate']='PASS' if all(x['mask']==0 for x in R['thermal']) else 'REVIEW';R['status']='PASS' if R['thermal_gate']=='PASS' else 'REVIEW';rc=0 if R['status']=='PASS' else 2
        # Correctness PASS is not a claim that every candidate meets realtime.
        log('720p screening (not live validation):')
        for name,z in R['summary']['720p'].items():log(name,'RT screen',z['realtime']['pacing_screen'],'unpaced elapsed FPS',z['unpaced']['elapsed_fps'],'headroom %',z['unpaced']['headroom_pct'])
    except Exception as e:R['status']='FAIL';R['error']=repr(e);log('FAIL:',repr(e));(out/'error.log').write_text(traceback.format_exc())
    finally:
        persist()
        if R['cases']:ck.writecsv(out/'cases.csv',R['cases'])
        if R['thermal']:ck.writecsv(out/'thermal.csv',R['thermal'])
        if R['runs']:
            data=[]
            for name,x in R['runs'].items():
                row={'run':name};row.update({k:x.get(k) for k in ('resolution','threads','gpu','pace','audit','submitted','exact_decoded','fps','capture_fps','elapsed_fps','headroom_pct','cpu_one_core_pct','self_rss_mib','render_queue_peak','warp_over_33ms_pct','queue_first100_p95_ms','queue_last100_p95_ms','pacing_screen')});row.update({k+'_p95_ms':x['timing_ms'].get(k,{}).get('p95') for k in ('rectify_ns','warp_ns','outside_submit','outside_capture','arrival_capture','render_queue_wait','submit_interval','gpu_gpu_finish_ns','gpu_count_ns','submit_to_capture_ns')});data.append(row)
            ck.writecsv(out/'comparison.csv',data)
        (out/'EXP05C3B.md').write_text((here/'README.md').read_text()+'\n## Results\n\n```json\n'+json.dumps({'status':R['status'],'summary':R['summary'],'error':R.get('error')},indent=2)+'\n```\n')
        with zipfile.ZipFile(out/'EXP05C3B-evidence.zip','w',zipfile.ZIP_DEFLATED) as z:
            for p in out.rglob('*'):
                if p.is_file() and not any(part in ('build','source','dist') for part in p.relative_to(out).parts) and p.suffix in ('.csv','.json','.log','.txt','.md','.sha256','.framehash','.py','.sh','.patch','.cpp','.inc') and p.stat().st_size<20_000_000:z.write(p,p.relative_to(out))
        log('Verification:',R['status']);log('Results:',out);log('Evidence:',out/'EXP05C3B-evidence.zip')
    return rc
if __name__=='__main__':raise SystemExit(main())
