import sys, json, csv, time, resource
from pathlib import Path
import cv2
import numpy as np
from scripts import experimental_xyz as ex
from scripts import day3c_headless as c05
from embedded_video_stabilizer import c03
out=Path(sys.argv[1]); out.mkdir(exist_ok=True,parents=True)
profile,intr=ex.read_profile(Path('C02-XYZ-experimental-profile.json'),Path('c01/validation'))
# Rectification uses intrinsics only; dummy bias is not used for motion processing.
cal=ex.experimental_calibration(profile,intr,{'gyro_bias_rad_s':[0.,0.,0.],'provenance':'EXP05A synthetic rectification only'})
r=c03.Rectifier(cal); u=c05.UploadRectifier(r)
assert u.maps is not None
m,f=u.maps
h,w=540,960
assert m.shape==(h,w,2) and f.shape==(h,w)
coords=m.astype(np.float32);coords[:,:,0]+=(f&31)/32.;coords[:,:,1]+=(f>>5)/32.
mask=np.full((h,w),255,np.uint8) if u.support_mask is None else u.support_mask[:,:,0].copy()
coords.tofile(out/'maps.bin');mask.tofile(out/'mask.bin')
y,x=np.indices((h,w));rng=np.random.default_rng(16)
a=np.stack([(x*3+y)%256,(y*5+x)%256,(x^y)%256,np.full_like(x,255)],axis=-1).astype(np.uint8)
b=rng.integers(0,256,(h,w,4),dtype=np.uint8);b[:,:,3]=255
frames=[a,b]
for i,im in enumerate(frames):
 suffix='' if i==0 else '2';im.tofile(out/f'input{suffix}.bin');u.apply(im).tofile(out/f'reference{suffix}.bin')
(out/'calibration.json').write_text(json.dumps({'K':intr['K'],'D':intr['D'],'size':[w,h],'invalid_pixels':int(np.count_nonzero(mask==0)),'C02':'FAIL (unchanged)'},indent=2))
for threads in (1,2,4):
 cv2.setNumThreads(threads);times=[]
 for i in range(20):u.apply(frames[i%2])
 c=time.process_time();wall=time.perf_counter()
 for i in range(120):
  t=time.perf_counter_ns();result=u.apply(frames[i%2]);times.append((time.perf_counter_ns()-t)/1e6)
 cpu=100*(time.process_time()-c)/(time.perf_counter()-wall)
 with (out/f'cpu{threads}.csv').open('w') as fcsv:
  writer=csv.writer(fcsv);writer.writerow(['frame','rectify_ms']);writer.writerows(enumerate(times))
 print(json.dumps({'case':f'CPU{threads}','threads':cv2.getNumThreads(),'p50_ms':float(np.percentile(times,50)),'p95_ms':float(np.percentile(times,95)),'p99_ms':float(np.percentile(times,99)),'max_ms':max(times),'cpu_pct_one_core':cpu,'peak_rss_mib_cumulative':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024}),flush=True)
