#!/usr/bin/env python3
import csv,json,sys,subprocess,hashlib,statistics,math
from pathlib import Path
import numpy as np
root,reference=map(Path,sys.argv[1:3]); n=840; w=960; h=540; y=w*h; size=y*3//2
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
    ok=all(v['mean_mae']<=1 and abs(v['mean_signed_difference'])<=1 and v['max_frame_mae']<=4 for v in planes.values())
    return {'planes':planes,'exact_decoded_frames':exact,'provisional_color_screen':'PASS' if ok else 'REVIEW'}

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
    stream,a=decode(name,path);del a
    result={'timing_ms':t,'fps':fps,'steady_frames':len(steady),'decoded_frames':n,'cpu_one_core_process_tree_pct':cpu,'self_rss_mib':m['peak_self_rss_kib']/1024,'child_rss_mib':m['peak_child_rss_kib']/1024,'render_queue_peak':m['render_queue_peak'],'peak_busy_slots':max(ns(x,'busy_slots') for x in q),'slots_used':slots,'count_readback_bytes_per_frame':count_bytes,'stream':stream,'h264_sha256':digest(path),'runtime':m}
    print(name,'fps',round(fps,3),'outside-submit P95',round(t['outside_lookahead_to_submit']['p95'],3),'outside-capture P95',round(t['outside_lookahead_to_capture']['p95'],3),'CPU',round(cpu,2),flush=True)
    return result

def compared(a,b):
    av=np.memmap(root/(a+'.yuv.tmp'),dtype=np.uint8,mode='r',shape=(n,size));bv=np.memmap(root/(b+'.yuv.tmp'),dtype=np.uint8,mode='r',shape=(n,size));c=compare(av,bv);del av,bv
    print(a,'vs',b,json.dumps(c),flush=True)
    return c

def cleanup():
    for p in root.glob('*.yuv.tmp'):p.unlink(missing_ok=True)

audit_only='--audit-only' in sys.argv[3:];status_file=root/('audit_verification.json' if audit_only else 'verification.json')
result={'scope':'C2B: B2B CPU rectification before lookahead vs GPU integer rectification after lookahead, both use same B2B direct encoder. RAW clone replaces CPU remap at ingress. GPU pass 1 RGBA8 intermediate; same-context pass 2 warp; final glFinish includes both GPU passes; compact count remains. No live or network claims. Audit excluded from benchmark.','runs':{},'comparisons':{},'checks':{}}
try:
    expected=lineage(reference);must(len(expected)==n,'bad B1 reference')
    if audit_only:
        audit=root/'direct_audit';must(lineage(audit)==expected,'audit lineage')
        for f,sz in [('preencode.bgra',n*y*4),('valid.mask',n*y)]:
            a=reference/f;b=audit/f;must(a.stat().st_size==b.stat().st_size==sz,f+' size')
            ha,hb=digest(a),digest(b);result['checks'][f]={'ref_sha256':ha,'actual_encoder_slot_sha256':hb,'exact':ha==hb};print(f,ha,hb,flush=True)
            must(ha==hb,f+' actual queued DMA-BUF differs from reference')
        result['audit']=inspect('direct_audit',True,True)
        _,a=decode('b1_audit_reference',reference/'stabilized.h264');del a
        result['comparisons']['audit']=compared('b1_audit_reference','direct_audit')
        result['status']='PASS' if result['comparisons']['audit']['exact_decoded_frames']==n else 'REVIEW'
    else:
        audit=json.loads((root/'audit_verification.json').read_text());must(audit['status']=='PASS','audit gate missing')
        must(audit['audit']['h264_sha256']==digest(root/'direct_audit/stabilized.h264'),'audit bitstream changed');result['audit']=audit
        for rep in (1,2):
            for mode in ('cpu','gpu'):
                name=f'r{rep}_{mode}';result['runs'][name]=inspect(name,True)
            a,b=f'r{rep}_cpu',f'r{rep}_gpu';result['comparisons'][f'repeat{rep}']=compared(a,b)
            cleanup()
        result['status']='PASS' if all(c['exact_decoded_frames']==n for c in result['comparisons'].values()) and all(v['fps']>=29.7 for v in result['runs'].values()) else 'REVIEW'
        cpu=[v for k,v in result['runs'].items() if k.endswith('_cpu')];gpu=[v for k,v in result['runs'].items() if k.endswith('_gpu')]
        def metric(v,k):return v['cpu_one_core_process_tree_pct'] if k=='CPU' else v['timing_ms'][k]['p95']
        result['paired_summary']={}
        for k in ['CPU','outside_lookahead_to_submit','outside_lookahead_to_capture','arrival_to_capture']:
            a=statistics.mean(metric(v,k) for v in cpu);b=statistics.mean(metric(v,k) for v in gpu)
            result['paired_summary'][k]={'cpu_rect':a,'gpu_rect':b,'change_pct':100*(b/a-1)}
        print('A/B summary (mean of two runs):',json.dumps(result['paired_summary'],indent=2),flush=True)
except Exception as e:
    result['status']='FAIL';result['error']=repr(e);print('FAIL:',repr(e),flush=True)
finally:cleanup()
status_file.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
if not audit_only:
    cols=['run','fps','cpu_one_core_process_tree_pct','self_rss_mib','child_rss_mib','render_queue_peak','peak_busy_slots','count_readback_bytes_per_frame']
    times=['outside_lookahead_to_submit','outside_lookahead_to_capture','warp_ns','readback_ns','compose_ns','pipe_ns','copy_ns','slot_wait_ns','qbuf_ns','buffer_return_ns','submit_to_capture_ns','gpu_input_upload_ns','gpu_mask_upload_ns','gpu_draw_ns','gpu_gpu_finish_ns','gpu_count_ns','gpu_rect_draw_ns','arrival_to_capture','lookahead_hold','render_queue_wait','submit_interval']
    with (root/'comparison.csv').open('w') as f:
        out=csv.writer(f);out.writerow(cols+[k+'_'+q+'_ms' for k in times for q in ('p50','p95','p99','max')])
        for name,x in result['runs'].items():out.writerow([name,*[x[k] for k in cols[1:]],*[x['timing_ms'].get(k,{}).get(q,'') for k in times for q in ('p50','p95','p99','max')]])
    short=['outside_lookahead_to_submit','outside_lookahead_to_capture','rectify_ns','warp_ns','gpu_gpu_finish_ns','gpu_rect_draw_ns','arrival_to_capture','readback_ns','copy_ns','gpu_count_ns','buffer_return_ns','submit_to_capture_ns']
    with (root/'summary_metrics.csv').open('w') as f:
        out=csv.writer(f);out.writerow(cols+[k+'_p95_ms' for k in short]+['outside_submit_p99_ms','outside_capture_p99_ms'])
        for name,x in result['runs'].items():out.writerow([name,*[x[k] for k in cols[1:]],*[x['timing_ms'].get(k,{}).get('p95','') for k in short],x['timing_ms']['outside_lookahead_to_submit']['p99'],x['timing_ms']['outside_lookahead_to_capture']['p99']])
    print((root/'summary_metrics.csv').read_text())
    with (root/'EXP05C2B.md').open('a') as f:f.write('\n## Result\n\nStatus: '+result['status']+'\n\n```csv\n'+(root/'summary_metrics.csv').read_text()+'```\n\nSee verification.json and comparison.csv for distributions, exact audits and color comparisons.\n')
print(('Audit verification' if audit_only else 'Verification')+':',result['status']);print('Results:',root)
raise SystemExit({'PASS':0,'REVIEW':2,'FAIL':1}[result['status']])
