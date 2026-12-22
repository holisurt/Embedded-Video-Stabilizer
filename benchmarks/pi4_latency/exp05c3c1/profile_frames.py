"""Offline, same-clock latency decomposition; no added instrumentation during replay."""
import statistics
import math
import b3_checks as ck

BUDGET_NS=1e9/30
STAGES=(
    'decode_read','rectify','producer_work','input_queue','pose',
    'lookahead_arrival_span','post_lookahead_ready','render_queue_wait',
    'slot_wait','input_upload','mask_upload','draw_submit','gpu_finish',
    'valid_count','warp_other','warp','submit_path','qbuf_with_lock',
    'render_service','submit_to_capture','buffer_return','outside_submit',
    'outside_capture','arrival_capture'
)

def percentile_stats(a):
    return dict(mean=statistics.mean(a)/1e6,**ck.dist(a),
                over_33ms_pct=100*sum(v>BUDGET_NS for v in a)/len(a))

def build(p, pixel_count):
    frames=ck.rows(p/'frames.csv')
    raw=ck.rows(p/'raw_ownership.csv')
    gpu=ck.rows(p/'gpu_direct.csv')
    sub=ck.rows(p/'dmabuf_submit.csv')
    ret={int(r['output_index']):r for r in ck.rows(p/'dmabuf_return.csv')}
    caps=ck.rows(p/'dmabuf_capture.csv')
    ck.need(len(frames)==len(raw)==len(gpu)==len(sub)==len(ret)==len(caps)==840,'profiling frame counts')
    out=[]
    first_arr=int(frames[0]['arrival_ns']); first_obs=int(frames[0]['observed_ns'])
    first_cap=int(caps[0]['capture_ns'])
    for j,(f,o,g,q,c) in enumerate(zip(frames,raw,gpu,sub,caps)):
        i=lambda r,k:int(r[k])
        ck.need(i(f,'frame_id')==i(f,'output_index')==i(o,'frame_id')==i(g,'frame_id')==i(g,'output_index')==i(q,'output_index')==i(c,'output_index')==j,'profiling ID match')
        ck.need(o['mode']=='cpu' and i(o,'direct_target')==0 and i(o,'allocation_ns')==0 and i(o,'frame_bytes')==pixel_count*4 and i(g,'rect_draw_ns')==0,'CPU2 path')
        a,l,d,r,s,cap=[i(f,k) for k in ('arrival_ns','latest_arrival_ns','ready_ns','render_start_ns','submitted_ns')]+[i(c,'capture_ns')]
        gpu_ready=i(g,'ready_ns')
        warp=i(f,'warp_ns'); pipe=i(f,'pipe_ns')
        ck.need(gpu_ready-r==warp and s-gpu_ready==pipe,'warp/submit wall-clock convention')
        dec=i(o,'decode_ns'); rect=i(f,'rectify_ns')
        ck.need(rect==i(o,'attach_ns')==i(o,'prepare_ns'),'CPU rectify timing convention')
        part={k:i(g,key) for k,key in [('input_upload','input_upload_ns'),('mask_upload','mask_upload_ns'),('draw_submit','draw_ns'),('gpu_finish','gpu_finish_ns'),('valid_count','count_ns')]}
        slot=i(q,'slot_wait_ns')
        z=dict(decode_read=dec,rectify=rect,producer_work=dec+rect,
            input_queue=i(f,'input_queue_ns'),pose=i(f,'pose_ns'),
            lookahead_arrival_span=l-a,post_lookahead_ready=d-l,render_queue_wait=r-d,
            slot_wait=slot,**part,warp_other=warp-slot-sum(part.values()),
            warp=warp,submit_path=pipe,qbuf_with_lock=i(q,'qbuf_ns'),
            render_service=s-r,submit_to_capture=cap-s,buffer_return=i(ret[j],'buffer_return_ns'),
            outside_submit=s-l,outside_capture=cap-l,arrival_capture=cap-a)
        ck.need(set(z)==set(STAGES) and min(z.values())>=0,'negative/missing stage frame '+str(j))
        ck.need(z['post_lookahead_ready']+z['render_queue_wait']+z['warp']+z['submit_path']+z['submit_to_capture']==z['outside_capture'],'outside latency identity')
        ck.need(z['lookahead_arrival_span']+z['outside_capture']==z['arrival_capture'],'arrival latency identity')
        ck.need(z['render_service']==warp+pipe and z['qbuf_with_lock']<=pipe,'render service identity')
        vp=i(f,'valid_pixels')
        row=dict(frame_id=j,steady=int(i(f,'lookahead_sensor_ns')-i(f,'sensor_ns')>=470_000_000),
            valid_pixels=vp,partial_support=int(vp<pixel_count),queue_depth=i(f,'render_queue_depth'),
            arrival_elapsed_ms=(a-first_arr)/1e6,capture_elapsed_ms=(cap-first_cap)/1e6,
            arrival_drift_ms=((a-first_arr)-(i(f,'observed_ns')-first_obs))/1e6,
            capture_drift_ms=((cap-first_cap)-(i(f,'observed_ns')-first_obs))/1e6)
        row.update({k+'_ms':v/1e6 for k,v in z.items()})
        out.append((row,z))
    steady=[(r,z) for r,z in out if r['steady']]
    ck.need([r['frame_id'] for r,z in steady]==list(range(825)),'full lookahead frame selection')
    stats={k:percentile_stats([z[k] for r,z in steady]) for k in STAGES}
    # Joint tail, not a sum of independently measured percentiles.
    tails=sorted(steady,key=lambda rz:rz[1]['outside_capture'],reverse=True)[:math.ceil(len(steady)*.05)]
    keys=('post_lookahead_ready','render_queue_wait','slot_wait','input_upload','mask_upload','draw_submit','gpu_finish','valid_count','warp_other','submit_path','submit_to_capture')
    tail_means={k:statistics.mean(z[k] for _,z in tails)/1e6 for k in keys}
    tail_means['outside_capture']=statistics.mean(z['outside_capture'] for _,z in tails)/1e6
    groups={}
    for name,value in [('partial',1),('full',0)]:
        a=[z for r,z in steady if r['partial_support']==value]
        groups[name]=dict(n=len(a)); groups[name].update({k:percentile_stats([z[k] for z in a]) for k in ('warp_other','valid_count','warp')} if a else {})
    rows=[r for r,z in out]
    queue_first=ck.dist([z['render_queue_wait'] for r,z in steady[:100]])['p95']
    queue_last=ck.dist([z['render_queue_wait'] for r,z in steady[-100:]])['p95']
    ci=[int(b['capture_ns'])-int(a['capture_ns']) for a,b in zip(caps[:824],caps[1:825])]
    si=[int(b['submitted_ns'])-int(a['submitted_ns']) for a,b in zip(sub[:824],sub[1:825])]
    ck.need(min(ci)>=0 and min(si)>=0,'nonmonotonic capture or submit')
    ck.writecsv(p/'frame_profile.csv',rows)
    ck.writecsv(p/'tail_frames.csv',[r for r,z in tails])
    ck.writecsv(p/'stage_profile.csv',[dict(stage=k,**v) for k,v in stats.items()])
    return dict(stages=stats,tail_frames=len(tails),tail_mean_ms=tail_means,
        support_groups=groups,queue_first100_p95_ms=queue_first,queue_last100_p95_ms=queue_last,
        arrival_drift_last_ms=steady[-1][0]['arrival_drift_ms'],
        capture_drift_last_ms=steady[-1][0]['capture_drift_ms'],
        capture_interval_ms=ck.dist(ci),submit_interval_ms=ck.dist(si))
