#!/usr/bin/env python3
import csv,json,sys,subprocess,hashlib,statistics,math
from pathlib import Path
import numpy as np
root,reference,baseline=map(Path,sys.argv[1:4]); n=840; w=960; h=540; y=w*h; size=y*3//2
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
def decode(name,path):
    dest=root/(name+'.yuv.tmp'); fmt=['-f','h264'] if path.suffix=='.h264' else []
    probe=subprocess.run(['ffprobe','-v','error',*fmt,'-select_streams','v:0','-show_entries','stream=codec_name,width,height,color_range,color_space,color_transfer,color_primaries','-of','json',str(path)],check=True,capture_output=True,text=True,timeout=60)
    stream=json.loads(probe.stdout)['streams'][0];assert (stream['codec_name'],stream['width'],stream['height'])==('h264',w,h),stream
    with (root/(name+'.decode.log')).open('wb') as log:
        subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-xerror','-hwaccel','none','-c:v','h264','-threads','2',*fmt,'-i',str(path),'-map','0:v:0','-an','-fps_mode','passthrough','-pix_fmt','yuv420p','-f','rawvideo','-threads:v','1',str(dest)],stderr=log,check=True,timeout=180)
    assert dest.stat().st_size==n*size,(name,dest.stat().st_size)
    return stream,np.memmap(dest,dtype=np.uint8,mode='r',shape=(n,size))
def compare(a,b):
    data={k:[] for k in ('Y','U','V')}; exact=0
    for i in range(n):
        d=a[i].astype(np.int16)-b[i].astype(np.int16);exact+=int(not np.any(d))
        for k,sl in [('Y',slice(0,y)),('U',slice(y,y+y//4)),('V',slice(y+y//4,size))]:
            v=d[sl];data[k].append((float(np.abs(v).mean()),float(v.mean()),float(np.square(v.astype(np.float32)).mean())))
    planes={}
    for k,vals in data.items():
        a=np.array(vals);mse=float(a[:,2].mean());planes[k]={'mean_mae':float(a[:,0].mean()),'max_frame_mae':float(a[:,0].max()),'mean_signed_difference':float(a[:,1].mean()),'psnr_db':10*math.log10(255**2/mse) if mse else None}
    ok=all(v['mean_mae']<=3 and abs(v['mean_signed_difference'])<=2 and v['max_frame_mae']<=8 for v in planes.values())
    return {'planes':planes,'exact_decoded_frames':exact,'provisional_color_screen':'PASS' if ok else 'REVIEW'}
result={'scope':'Stabilized paced replay only; copied CPU BGRA canvas to RGBA BGR4 CMA DMA-BUF, direct V4L2 worker. No GPU readback removal, streaming, or display timing. Baseline submit=FFmpeg pipe return; candidate submit=QBUF return. Not identical encoder completion endpoints.','runs':{},'comparisons':{},'checks':{}}
try:
    expected=lineage(baseline);assert len(expected)==n and lineage(reference)==expected
    audit=root/'candidate_audit';assert lineage(audit)==expected,'candidate audit lineage differs'
    for f,sz in [('preencode.bgra',n*y*4),('valid.mask',n*y)]:
        a=reference/f;b=audit/f
        assert a.stat().st_size==b.stat().st_size==sz,(f,'size mismatch')
        result['checks'][f+'_sha256_exact']=digest(a)==digest(b)
    if not all(result['checks'].values()):raise ValueError('preencode or validity mask differs; stop integration')
    print('Exact preencode pixels and masks: PASS, all 840 frames',flush=True)
    for rep in (1,2):
        for mode in ('reference','candidate'):
            name=f'r{rep}_{mode}'; p=root/name; m=json.loads((p/'metrics.json').read_text());r=rows(p/'frames.csv')
            assert lineage(p)==expected and len(r)==m['submitted_frames']==n and m['invalid_frames']==m['dropped_frames']==0 and 'V3D' in m['renderer'],name
            steady=[x for x in r if int(x['lookahead_sensor_ns'])-int(x['sensor_ns'])>=470_000_000]; assert len(steady)==825
            ids={int(x['output_index']) for x in steady}; frames={int(x['output_index']):x for x in r}; ns=lambda a,k:int(a[k])
            t={k:dist([ns(x,k) for x in steady]) for k in ['rectify_ns','warp_ns','readback_ns','compose_ns','i420_ns','pipe_ns']}
            t['outside_lookahead_to_submit']=dist([ns(x,'submitted_ns')-ns(x,'latest_arrival_ns') for x in steady]);t['render_queue_wait']=dist([ns(x,'render_start_ns')-ns(x,'ready_ns') for x in steady])
            intervals=[ns(b,'submitted_ns')-ns(a,'submitted_ns') for a,b in zip(steady,steady[1:])];t['submit_interval']=dist(intervals)
            fps=1e9/statistics.mean(intervals);cpu=(m['cpu_self_ms']+m['cpu_children_ms'])*1e8/m['elapsed_ns']
            path=p/('stabilized.h264' if mode=='candidate' else 'stabilized.mp4')
            if mode=='candidate':
                q=rows(p/'dmabuf_submit.csv');ret=rows(p/'dmabuf_return.csv');cap=rows(p/'dmabuf_capture.csv');expect=list(range(n))
                assert [int(x['output_index']) for x in q]==expect and sorted(int(x['output_index']) for x in ret)==expect and [int(x['output_index']) for x in cap]==expect
                assert [int(x['timestamp_us']) for x in cap]==[i//30*1000000+i%30*1000000//30 for i in expect]
                for x in q:assert ns(x,'submitted_ns')==ns(frames[int(x['output_index'])],'submitted_ns')
                for x in cap:
                    i=int(x['output_index']); assert ns(x,'submitted_ns')==ns(frames[i],'submitted_ns') and ns(x,'capture_ns')-ns(x,'submitted_ns')==ns(x,'submit_to_capture_ns')
                for x in ret:
                    i=int(x['output_index']);assert ns(x,'returned_ns')-ns(frames[i],'submitted_ns')==ns(x,'buffer_return_ns')
                for data,k in [(q,'copy_ns'),(q,'slot_wait_ns'),(q,'qbuf_ns'),(ret,'buffer_return_ns'),(cap,'submit_to_capture_ns')]: t[k]=dist([ns(x,k) for x in data if int(x['output_index']) in ids])
                t['outside_lookahead_to_capture']=dist([ns(x,'capture_ns')-ns(frames[int(x['output_index'])],'latest_arrival_ns') for x in cap if int(x['output_index']) in ids])
                peak=max(int(x['busy_slots']) for x in q)
            else:peak=None
            stream,a=decode(name,path);del a
            result['runs'][name]={'timing_ms':t,'fps':fps,'steady_frames':len(steady),'decoded_frames':n,'cpu_one_core_process_tree_pct':cpu,'self_rss_mib':m['peak_self_rss_kib']/1024,'child_rss_mib':m['peak_child_rss_kib']/1024,'render_queue_peak':m['render_queue_peak'],'peak_busy_slots':peak,'stream':stream,'runtime':m}
            print(name,'fps',round(fps,3),'outside-submit P95',round(t['outside_lookahead_to_submit']['p95'],3),'CPU',round(cpu,2),flush=True)
        a=np.memmap(root/f'r{rep}_reference.yuv.tmp',dtype=np.uint8,mode='r',shape=(n,size));b=np.memmap(root/f'r{rep}_candidate.yuv.tmp',dtype=np.uint8,mode='r',shape=(n,size));c=compare(a,b);del a,b
        result['comparisons'][f'repeat{rep}']=c
        print(f'repeat{rep} color:',json.dumps(c),flush=True)
        for mode in ('reference','candidate'):(root/f'r{rep}_{mode}.yuv.tmp').unlink(missing_ok=True)
    # Separate dump run is also decoded and compared against the previous exact reference.
    _,a=decode('audit_reference',reference/'stabilized.mp4');_,b=decode('audit_candidate',audit/'stabilized.h264');result['comparisons']['audit']=compare(a,b);del a,b
    result['status']='PASS' if all(x['provisional_color_screen']=='PASS' for x in result['comparisons'].values()) and all(x['fps']>=29.7 for x in result['runs'].values()) else 'REVIEW'
except Exception as e:
    result['status']='FAIL';result['error']=repr(e);print('FAIL:',repr(e),flush=True)
finally:
    for p in root.glob('*.yuv.tmp'):p.unlink(missing_ok=True)
(root/'verification.json').write_text(json.dumps(result,indent=2)+'\n')
cols=['run','fps','cpu_one_core_process_tree_pct','self_rss_mib','child_rss_mib','render_queue_peak','peak_busy_slots','outside_submit_p50_ms','outside_submit_p95_ms','outside_submit_p99_ms','outside_capture_p95_ms','readback_p95_ms','i420_p95_ms','pipe_or_copy_qbuf_p95_ms','copy_p95_ms','slot_wait_p95_ms','buffer_return_p95_ms','submit_to_capture_p95_ms']
with (root/'comparison.csv').open('w') as f:
    out=csv.writer(f);out.writerow(cols)
    for name,x in result['runs'].items():
        t=x['timing_ms'];g=lambda k,p='p95':t.get(k,{}).get(p,'')
        out.writerow([name,*[x[k] for k in cols[1:7]],g('outside_lookahead_to_submit','p50'),g('outside_lookahead_to_submit'),g('outside_lookahead_to_submit','p99'),g('outside_lookahead_to_capture'),g('readback_ns'),g('i420_ns'),g('pipe_ns'),g('copy_ns'),g('slot_wait_ns'),g('buffer_return_ns'),g('submit_to_capture_ns')])
with (root/'EXP05C1B1.md').open('a') as f:
    f.write('\n## Verification\n\nStatus: '+result['status']+'\n\n'+result['scope']+'\n\n```csv\n'+(root/'comparison.csv').read_text()+'```\n\nSee verification.json for exact checks, color metrics, and per-run distributions.\n')
print((root/'comparison.csv').read_text());print('Verification:',result['status']);print('Results:',root)
raise SystemExit({'PASS':0,'REVIEW':2,'FAIL':1}[result['status']])
