#!/usr/bin/env python3
import csv,sys,json,hashlib,statistics,math
from pathlib import Path
out,ref=map(Path,sys.argv[1:3]); run=out/'audit'; n=840; w=960; h=540
keys='frame_id sensor_ns observed_ns status reason phase output_index lookahead_sensor_ns lookahead_observed_ns valid_pixels qw qx qy qz sw sx sy sz h00 h01 h02 h10 h11 h12 h20 h21 h22'.split()
def rows(p):
    with p.open() as f:return list(csv.DictReader(f))
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def dist(a):
    v=sorted(a); p=lambda q:v[math.floor((len(v)-1)*q)]+((len(v)-1)*q%1)*(v[math.ceil((len(v)-1)*q)]-v[math.floor((len(v)-1)*q)])
    return {'p50':p(.5),'p95':p(.95),'p99':p(.99),'max':v[-1]}
r={'scope':'Full sealed 840-frame stabilized replay, audit-only scratch RGBA CMA FBO. Same source texture, homography and interpolation; original CPU rectification support mask applied by candidate shader, alpha encodes validity. Compare actual mapped DMA-BUF bytes to original CPU output after channel reorder. Scratch is NOT encoded; original B1 encoder remains in use. No speedup or real-time inference from duplicate-render audit.'}
try:
    a=rows(ref/'frames.csv'); b=rows(run/'frames.csv'); c=rows(run/'gpu_direct_audit.csv');
    assert len(a)==len(b)==len(c)==n,'frame count'
    assert [[x[k] for k in keys] for x in a]==[[x[k] for k in keys] for x in b],'original path lineage changed'
    r['original_lineage_exact']=True
    for name,sz in [('preencode.bgra',n*w*h*4),('valid.mask',n*w*h)]:
        assert (run/name).stat().st_size==(ref/name).stat().st_size==sz,name+' size'
        s,t=sha(ref/name),sha(run/name);r[name]={'ref_sha256':s,'audit_original_sha256':t,'exact':s==t};assert s==t,name+' original path changed'
    assert [x['frame_id'] for x in c]==[x['frame_id'] for x in a],'audit ID order'
    assert all(int(x['pixels'])==w*h for x in c),'audit pixel count'
    m=json.loads((run/'metrics.json').read_text());assert m['submitted_frames']==n and m['invalid_frames']==m['dropped_frames']==0 and 'V3D' in m['renderer'],'runtime incomplete'
    for name in ['dmabuf_submit.csv','dmabuf_return.csv','dmabuf_capture.csv']:
        ids=[int(x['output_index']) for x in rows(run/name)];assert sorted(ids)==list(range(n)),name+' incomplete'
    sums={k:sum(int(x[k]) for x in c) for k in ['pixels','different_pixels','different_bytes','abs_sum','mask_mismatch','invalid_nonzero']}
    r.update(sums);r['max_error']=max(int(x['max_error']) for x in c);r['mean_absolute_byte_error']=sums['abs_sum']/(4*sums['pixels']);r['exact_frames']=sum(int(x['different_bytes'])==0 for x in c);r['valid_count_mismatch_frames']=sum(int(x['valid_pixels'])!=int(y['valid_pixels']) for x,y in zip(c,a));r['reference_partial_support_frames']=sum(int(x['valid_pixels'])<w*h for x in a)
    r['audit_stage_ms_not_benchmark']={k:dist([int(x[k])/1e6 for x in c]) for k in ['input_upload_ns','mask_upload_ns','draw_ns','finish_ns','check_ns']}
    r['status']='PASS' if r['exact_frames']==n and not any(r[k] for k in ['mask_mismatch','invalid_nonzero','valid_count_mismatch_frames','max_error']) else 'REVIEW'
    with (out/'mismatch_frames.csv').open('w') as f:
        dw=csv.DictWriter(f,fieldnames=list(c[0]));dw.writeheader();dw.writerows(x for x in c if any(int(x[k]) for k in ['different_bytes','mask_mismatch','invalid_nonzero']))
except Exception as e:r['status']='FAIL';r['error']=repr(e)
(out/'verification.json').write_text(json.dumps(r,indent=2)+'\n')
print(json.dumps(r,indent=2));print('Verification:',r['status'])
with (out/'EXP05C1B2A.md').open('a') as f:
    f.write('\n## Results\n\n```json\n'+json.dumps(r,indent=2)+'\n```\n')
sys.exit({'PASS':0,'REVIEW':2,'FAIL':1}[r['status']])
