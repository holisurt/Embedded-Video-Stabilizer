import csv, json, sys, time
from pathlib import Path
import cv2
import numpy as np

mode, folder = sys.argv[1:3]
out = Path(folder)
w,h = 960,540
names=['identity','roll','pitch','yaw','xyz','large']
angles=[(0,0,0),(0,0,5),(4,0,0),(0,4,0),(3,-4,6),(10,-12,15)]
y,x=np.indices((h,w),dtype=np.float64)

def load(name,dtype,shape):
    return np.fromfile(out/name,dtype=dtype).reshape(shape)

def stats(a):
    return {k:float(v) for k,v in zip(('p50','p95','p99','max'),[*np.percentile(a,[50,95,99]),np.max(a)])}

def rotation(ax,ay,az):
    a,b,c=np.deg2rad([ax,ay,az]); ca,sa=np.cos(a),np.sin(a); cb,sb=np.cos(b),np.sin(b); cc,sc=np.cos(c),np.sin(c)
    return np.array([[cc,-sc,0],[sc,cc,0],[0,0,1]])@np.array([[cb,0,sb],[0,1,0],[-sb,0,cb]])@np.array([[1,0,0],[0,ca,-sa],[0,sa,ca]])

if mode=='prepare':
    from scripts import experimental_xyz as ex
    from scripts import day3c_headless as c05
    from embedded_video_stabilizer import c03
    from embedded_video_stabilizer.stab.warp import center_zoom
    profile,intr=ex.read_profile(Path('C02-XYZ-experimental-profile.json'),Path('c01/validation'))
    cal=ex.experimental_calibration(profile,intr,{'gyro_bias_rad_s':[0.,0.,0.],'provenance':'EXP05B synthetic only'})
    r=c03.Rectifier(cal); u=c05.UploadRectifier(r)
    m,f=u.maps; coords=m.astype(np.float32); coords[:,:,0]+=(f&31)/32.;coords[:,:,1]+=(f>>5)/32.
    mask=np.full((h,w),255,np.uint8) if u.support_mask is None else u.support_mask[:,:,0].copy()
    coords.tofile(out/'maps.bin');mask.tofile(out/'mask.bin')
    xi=x.astype(np.int32); yi=y.astype(np.int32)
    a=np.stack([(xi*3+yi)%256,(yi*5+xi)%256,(xi^yi)%256,np.full_like(xi,255)],axis=-1).astype(np.uint8)
    b=np.random.default_rng(16).integers(0,256,(h,w,4),dtype=np.uint8);b[:,:,3]=255
    frames=[a,b]
    for i,im in enumerate(frames):
        suffix='' if i==0 else '2'; im.tofile(out/f'input{suffix}.bin');u.apply(im).tofile(out/f'reference{suffix}.bin')
    K=np.asarray(intr['K'],dtype=np.float64); matrices=[]; meta=[]
    for name,angle in zip(names,angles):
        zoom=1.0 if name=='identity' else 1.12
        H=np.linalg.inv(center_zoom((w,h),zoom)@K@rotation(*angle)@np.linalg.inv(K));matrices.append(H.T.astype(np.float32));meta.append({'name':name,'angles_xyz_deg':angle,'zoom':zoom,'output_to_rectified':H.tolist()})
    np.asarray(matrices).tofile(out/'homographies.bin')
    (out/'geometry.json').write_text(json.dumps({'K':intr['K'],'D':intr['D'],'C02':'FAIL','transforms':meta},indent=2))
    cv2.setNumThreads(2)
    for i in range(24):u.apply(frames[(i//6)%2])
    timings=[]; c=time.process_time(); wall=time.perf_counter()
    for i in range(120):
        t=time.perf_counter_ns();u.apply(frames[(i//6)%2]);timings.append((time.perf_counter_ns()-t)/1e6)
    cpu=100*(time.process_time()-c)/(time.perf_counter()-wall)
    np.savetxt(out/'cpu_rectify.csv',np.column_stack((np.arange(120),timings)),delimiter=',',header='frame,rectify_ms',comments='')
    print('CPU2 rectify',stats(timings),'cpu_pct_one_core',cpu)
    sys.exit(0)

coords=load('maps.bin',np.float32,(h,w,2));mask=load('mask.bin',np.uint8,(h,w))>0
mats=load('homographies.bin',np.float32,(6,3,3)).transpose(0,2,1).astype(np.float64)

def bilinear(im, px, py):
    ix=np.floor(px).astype(np.int32);iy=np.floor(py).astype(np.int32);fx=px-ix;fy=py-iy
    result=np.zeros((*px.shape,im.shape[2]),np.float64)
    for dx,dy,weight in [(0,0,(1-fx)*(1-fy)),(1,0,fx*(1-fy)),(0,1,(1-fx)*fy),(1,1,fx*fy)]:
        xx=ix+dx;yy=iy+dy;ok=(xx>=0)&(xx<w)&(yy>=0)&(yy<h)
        result+=im[np.clip(yy,0,h-1),np.clip(xx,0,w-1)]*(weight*ok)[...,None]
    return result

def compare(a,b,valid):
    d=a[valid,:3].astype(np.float64)-b[valid,:3].astype(np.float64)
    if not d.size:return {'mae':None,'rmse':None,'psnr_db':None,'max':None}
    mse=np.mean(d*d)
    return {'mae':float(np.mean(abs(d))),'rmse':float(np.sqrt(mse)),'psnr_db':float(10*np.log10(255**2/mse)) if mse else None,'max':float(np.max(abs(d)))}

rows=[]; allpass=True
for index in range(12):
    k=index%6;suffix='' if index<6 else '2'; im=load(f'input{suffix}.bin',np.uint8,(h,w,4));rect=load(f'reference{suffix}.bin',np.uint8,(h,w,4))
    H=mats[k]; z=H[2,0]*x+H[2,1]*y+H[2,2];rx=(H[0,0]*x+H[0,1]*y+H[0,2])/z;ry=(H[1,0]*x+H[1,1]*y+H[1,2])/z
    inside=(rx>=-.0001)&(rx<=w-1+.0001)&(ry>=-.0001)&(ry<=h-1+.0001)
    rx=np.rint(np.clip(rx,0,w-1)*32)/32;ry=np.rint(np.clip(ry,0,h-1)*32)/32
    support=bilinear(mask[...,None],rx,ry)[...,0];valid=inside&(support>=.999999)
    # Float64 independent CPU reference of the shader's specified interpolation.
    two=np.rint(bilinear(rect,rx,ry)).clip(0,255).astype(np.uint8);two[~valid]=0
    source=bilinear(coords,rx,ry);fused=np.rint(bilinear(im,source[...,0],source[...,1])).clip(0,255).astype(np.uint8);fused[~valid]=0
    for case in ('baseline','two','fused'):
        file=out/f'{case}_{index}.bin'
        if not file.exists():allpass=False;continue
        got=load(file.name,np.uint8,(h,w,4)); expected=fused if case=='fused' else two
        # alpha can be fractional at raw-image borders; compare nonzero mask against expected alpha.
        actual_valid=got[...,3]>0; expected_valid=expected[...,3]>0
        disagree=float(np.mean(actual_valid!=expected_valid)); common=valid&actual_valid&expected_valid
        parity=compare(got,expected,common); difference=compare(got,two,valid&actual_valid&(two[...,3]>0))
        invalid=int(np.count_nonzero(got[~valid])); invalid_fraction=invalid/(h*w*4)
        # Provisional engineering gates: small floating-point coordinate differences allowed.
        passed=parity['mae'] is not None and parity['mae']<=.15 and disagree<=.001 and invalid_fraction<=.001
        allpass &= passed
        row={'case':case,'transform':names[k],'input':index//6,'reference_valid_fraction':float(np.mean(valid)),'mask_disagree_fraction':disagree,'invalid_nonzero_channels':invalid,'parity':parity,'difference_vs_two_pass':difference,'status':'PASS' if passed else 'FAIL'};rows.append(row)
        print(json.dumps(row),flush=True)
(out/'verification.json').write_text(json.dumps(rows,indent=2))
# B1 is a staged estimate, not a measured integrated pipeline.
for case in ('baseline','two','fused'):
    file=out/f'{case}.csv'
    if not file.exists():continue
    data=np.genfromtxt(file,delimiter=',',names=True); a=data['total_ms']
    if case=='baseline':
        cpu=np.genfromtxt(out/'cpu_rectify.csv',delimiter=',',names=True)['rectify_ms']; a=a+cpu
        np.savetxt(out/'baseline_staged.csv',np.column_stack((np.arange(len(a)),a)),delimiter=',',header='frame,staged_total_ms',comments='')
    print(case,'staged CPU+GPU estimate' if case=='baseline' else 'GPU measured no readback',stats(a))
print('verification_status='+('PASS' if allpass and len(rows)==36 else 'FAIL'))
sys.exit(0 if allpass and len(rows)==36 else 1)
