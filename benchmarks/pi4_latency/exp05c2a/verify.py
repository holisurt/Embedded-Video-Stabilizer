#!/usr/bin/env python3
import csv, json, math, sys, zipfile, hashlib
from pathlib import Path
out=Path(sys.argv[1]);n=840;pix=960*540
with (out/'frames.csv').open() as f: rows=list(csv.DictReader(f))
assert len(rows)==n and [int(r['frame_index']) for r in rows]==list(range(n))
ints=['different_pixels','different_bytes','max_error','abs_sum','squared_sum','invalid_nonzero_bytes']
for r in rows:
    for key in ints:r[key]=int(r[key]);assert r[key]>=0
    assert r['different_pixels']<=pix and r['different_bytes']<=pix*4 and r['max_error']<=255
    assert r['different_pixels']<=r['different_bytes']<=4*r['different_pixels']
    assert (r['different_bytes']==0)==(r['max_error']==0)==(r['abs_sum']==0)==(r['squared_sum']==0)
    assert r['different_bytes']<=r['abs_sum']<=r['different_bytes']*255
    assert r['invalid_nonzero_bytes']<=pix*4
bad=[r for r in rows if r['different_bytes'] or r['invalid_nonzero_bytes']]
with (out/'mismatch_frames.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(bad)
def dist(key):
    a=sorted(float(r[key]) for r in rows);assert all(math.isfinite(x) and x>=0 for x in a)
    def q(p):
        j=(len(a)-1)*p;k=int(j);return a[k]+(a[min(k+1,len(a)-1)]-a[k])*(j-k)
    return dict(p50=q(.5),p95=q(.95),p99=q(.99),max=a[-1])
assert (out/'map1.bin').stat().st_size==pix*4 and (out/'map2.bin').stat().st_size==pix*2 and (out/'invalid.bin').stat().st_size==pix
mask=(out/'invalid.bin').read_bytes();assert set(mask)<={0,255}
res=dict(scope='Isolated CPU vs V3D rectification on sealed 840-frame replay. Original fixed-point OpenCV maps and invalid mask, integer bilinear interpolation, all four byte channels, RGBA8 intermediate target. Not an integrated performance test. No changes to pose, B2B executable, calibration or C02.',frames=n,pixels=n*pix,exact_frames=sum(r['different_bytes']==0 for r in rows),different_pixels=sum(r['different_pixels'] for r in rows),different_bytes=sum(r['different_bytes'] for r in rows),max_error=max(r['max_error'] for r in rows),mean_absolute_byte_error=sum(r['abs_sum'] for r in rows)/(n*pix*4),rmse=math.sqrt(sum(r['squared_sum'] for r in rows)/(n*pix*4)),invalid_nonzero_bytes=sum(r['invalid_nonzero_bytes'] for r in rows),static_invalid_pixels=mask.count(255),map_sha256={x:hashlib.sha256((out/x).read_bytes()).hexdigest() for x in ['map1.bin','map2.bin','invalid.bin']},audit_stage_ms_not_benchmark={k:dist(k) for k in ['cpu_ms','input_upload_ms','draw_ms','finish_ms','gpu_total_no_readback_ms','audit_readback_ms']},status='PASS' if not bad else 'REVIEW')
(out/'verification.json').write_text(json.dumps(res,indent=2,allow_nan=False)+'\n')
(out/'EXP05C2A.md').write_text('# EXP05C.2a - Exact GPU rectification audit\n\n'+res['scope']+'\n\nStrict gate: all 840 frames byte-exact, no nonzero invalid bytes. If REVIEW, stop before integration. Timing is diagnostic only; CPU and GPU both execute each frame, decode runs concurrently, audit readback included separately. GPU target is not sent to warp or encoder.\n\n```json\n'+json.dumps(res,indent=2)+'\n```\n')
print(json.dumps(res,indent=2));print('Verification:',res['status'])
with zipfile.ZipFile(out/'EXP05C2A-evidence.zip','w',compression=zipfile.ZIP_DEFLATED) as z:
    for name in ('verification.json','EXP05C2A.md','frames.csv','mismatch_frames.csv','calibration.json','original_rectifier.inc','probe.cpp','prepare.py','verify.py','exp05c2a.sh','provenance.sha256','build.log','probe.log','decoder.log','probe_video.csv','thermal.txt'):
        if (out/name).is_file():z.write(out/name,name)
print('Results:',out);print('Evidence:',out/'EXP05C2A-evidence.zip')
sys.exit(0 if res['status']=='PASS' else 2)
