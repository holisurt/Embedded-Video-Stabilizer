#!/usr/bin/env python3
import csv, hashlib, json, math, sys
from pathlib import Path
src,c01,cap,profile,out=map(Path,sys.argv[1:])
s=src.read_text();start=s.index('Rectifier::Rectifier(const Profile &profile)');end=s.index('bool Rectifier::fully_supported',start)
fragment=s[start:end]
for anchor in ('cv::initUndistortRectifyMap(profile.intrinsics, profile.distortion','cv::convertMaps(x, y, map1_, map2_, CV_16SC2);','cv::remap(pixels, rectified, map1_, map2_, cv::INTER_LINEAR);','rectified.setTo(cv::Scalar::all(0), invalid_);'):
    if fragment.count(anchor)!=1:raise ValueError('Unexpected Rectifier source: '+anchor)
(out/'original_rectifier.inc').write_text(fragment)
p=json.loads(profile.read_text());assert p['c02_validation']=='FAIL' and p['image_size']==[960,540] and p['fps']==30 and p['lookahead']==15 and p['offset_ns']==18000000 and p['zoom']==1.24
j=json.loads((c01/'intrinsics.json').read_text());assert j['c01_intrinsics_validation']=='PASS'
K=j['K'];D=j['D'];assert len(K)==3 and all(len(row)==3 for row in K) and len(D)==5
values=[float(x) for row in K for x in row]+[float(x) for x in D];assert all(map(math.isfinite,values))
(out/'calibration.txt').write_text(' '.join(format(x,'.17g') for x in values)+'\n')
(out/'calibration.json').write_text(json.dumps({'K':K,'D':D,'profile':p,'rectifier_source_sha256':hashlib.sha256(fragment.encode()).hexdigest()},indent=2)+'\n')
with (cap/'frames.csv').open() as f:r=list(csv.DictReader(f))
assert len(r)==840 and [int(x['frame_id']) for x in r]==list(range(840)) and all(x['status']=='queued' for x in r)
print('Original Rectifier constructor/apply extracted; sealed K/D and 840 source IDs validated')
