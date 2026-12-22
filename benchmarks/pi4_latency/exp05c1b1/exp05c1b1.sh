#!/usr/bin/env bash
set -euo pipefail
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
DEPLOY="$HOME/project16-xyz-cpp-crop-trial.qN3wlr"
ORIG="$DEPLOY/dist/bin/xyz_stabilizer"
PROFILE="$DEPLOY/source/configs/xyz-demo.json"
C01="$DEPLOY/c01"
CAP="$HOME/project16-xyz-cpp/capture-v2-retry"
BASE="$HOME/project16-exp/results/EXP05C0/run_20261221_120735/stabilized"
REF="$HOME/project16-exp/results/EXP05C1/run_20261221_122557/reference"
mkdir -p "$HOME/project16-exp/results/EXP05C1B1"
OUT=$(mktemp -d "$HOME/project16-exp/results/EXP05C1B1/run_$(date +%Y%m%d_%H%M%S)_XXXXXX")
exec > >(tee "$OUT/summary.txt") 2>&1
trap 'rc=$?; echo "Exit: $rc | Results: $OUT"' EXIT
printf 'EXP05C1B1 | %s | %s\n' "$(date -Is)" "$OUT"
cp "$HERE"/{dmabuf_encoder.hpp,patch_runtime.py,verify.py,exp05c1b1.sh} "$OUT/"
cat > "$OUT/EXP05C1B1.md" <<'MD'
# EXP05C.1b.1 - Native runtime encoder integration

Objective: integrate the already validated BGR4/CMA V4L2 path into a copy of the native C++ runtime, without changing rectification, pose, smoothing, lookahead, homography, warp, masks, or composition. Stabilized 960x540 replay only. The reference arm uses the original libyuv/FFmpeg encoder branch of the same rebuilt executable. The candidate uses a CPU BGRA-to-RGBA copy into CMA DMA-BUF, direct QBUF, and an independent drain worker servicing both OUTPUT and CAPTURE. No new GPU upload, no removal of GPU readback. BGR4 byte order validated by earlier EXP04E2/05C1; 2 Mbps, GOP30, no B-frames, four requested input slots and six capture slots. No software encoding fallback.

Separate full 840-frame dump audit against EXP05C1 reference, plus two paced timing repetitions with reversed arm order. Exact lineage, pose, homography and valid pixels required; full BGRA and mask SHA-256 parity required in dump run. Strict software decode of all outputs and provisional YUV color screen. C02 remains FAIL. No live camera, UDP, physical display latency, or internal-driver-copy claims. Timing endpoints differ: reference submitted_ns is FFmpeg pipe write return; candidate submitted_ns is actual QBUF return. Compare application submission and CPU, not identical encoder completion latency. Candidate capture ledger adds actual application-observed H264 availability. Candidate pipe_ns is copy/slot wait/QBUF, not a pipe; i420_ns=0. Raw H264 file write is inside candidate timing; optional MP4 remux is outside timing. Peak RSS excludes some driver-owned memory. Rebuild/source-copy and exact parity guard against unnoticed changes; no original source or previous runs modified.
MD
printf '%s  %s\n' 118dabd189393fc15399d48f063dd420789218b69cc85c2b47d2c825731321c4 "$ORIG" | sha256sum -c -
(cd "$C01"; printf '%s  SHA256SUMS\n' 08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
(cd "$CAP"; printf '%s  SHA256SUMS\n' 29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
cmp "$PROFILE" "$BASE/profile.json"
cmp "$PROFILE" "$REF/profile.json"
for f in "$REF/preencode.bgra" "$REF/valid.mask" "$REF/frames.csv" "$REF/stabilized.mp4" "$BASE/frames.csv"; do test -r "$f"; done
python3 - "$BASE" "$REF" <<'PY'
import csv,sys
from pathlib import Path
b,r=map(Path,sys.argv[1:]); keys='frame_id sensor_ns observed_ns status reason phase output_index lookahead_sensor_ns lookahead_observed_ns valid_pixels qw qx qy qz sw sx sy sz h00 h01 h02 h10 h11 h12 h20 h21 h22'.split()
def read(p):
    with (p/'frames.csv').open() as f:return [[x[k] for k in keys] for x in csv.DictReader(f)]
a,c=read(b),read(r);assert len(a)==len(c)==840 and a==c
assert (r/'preencode.bgra').stat().st_size==840*960*540*4 and (r/'valid.mask').stat().st_size==840*960*540
print('Existing baseline and dump reference lineage: EXACT')
PY
python3 -c 'import numpy'
command -v cmake; command -v g++; command -v ffmpeg; command -v ffprobe
if command -v fuser >/dev/null && fuser /dev/video11 >/dev/null 2>&1; then echo 'Encoder busy'; exit 1; fi
avail=$(df -Pk "$OUT" | awk 'NR==2{print $4}'); test "$avail" -gt 7000000 || { echo 'Need at least 7 GB free'; exit 1; }
SDK=${SDK:-$(sed -n 's/^XYZ_OPENCV_SDK:PATH=//p' "$DEPLOY/build/CMakeCache.txt" | head -1)}
SDK=${SDK:-$HOME/project16-day2/run.xvPF9ocr/outputs/sdk-download/root}
test -d "$SDK/usr/include/opencv4" || { echo "SDK missing: $SDK"; exit 1; }
export PKG_CONFIG_PATH="$SDK/usr/lib/$(gcc -print-multiarch)/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
export PKG_CONFIG_SYSROOT_DIR="$SDK"
echo "SDK=$SDK"
# Reuse extracted SDK. Do not run apt or edit original checkout.
mkdir -p "$OUT/source"
cp -a "$DEPLOY/source/native" "$OUT/source/native"
(cd "$DEPLOY/source/native"; find . -type f -print0 | sort -z | xargs -0 sha256sum) > "$OUT/original_native.sha256"
(cd "$OUT/source/native"; sha256sum --strict -c "$OUT/original_native.sha256") > "$OUT/source_copy_check.log"
cp "$OUT/dmabuf_encoder.hpp" "$OUT/source/native/xyz/"
test -f "$OUT/source/native/xyz/render.cpp" && test ! -L "$OUT/source/native/xyz/render.cpp"
python3 "$OUT/patch_runtime.py" "$OUT/source/native/xyz/render.cpp"
diff -u "$DEPLOY/source/native/xyz/render.cpp" "$OUT/source/native/xyz/render.cpp" > "$OUT/render.patch" || test "$?" = 1
# Check every original native file except the one intentional patch.
(cd "$OUT/source/native"; grep -v '  ./xyz/render.cpp$' "$OUT/original_native.sha256" | sha256sum --strict -c -) > "$OUT/unchanged_native_check.log"
sha256sum "$ORIG" "$PROFILE" "$REF/frames.csv" "$BASE/frames.csv" "$OUT/source/native/xyz/render.cpp" "$OUT/dmabuf_encoder.hpp" > "$OUT/provenance.sha256"
# Match published normal build; abort if deployment enabled experimental PBO/sanitizer.
if grep -Eq '^EVS_(PBO_EXPERIMENT|SANITIZE):BOOL=ON$' "$DEPLOY/build/CMakeCache.txt"; then echo 'Original build uses experimental flags; inspect before proceeding'; exit 1; fi
cmake -S "$OUT/source/native" -B "$OUT/build" -DCMAKE_BUILD_TYPE=Release -DEVS_BUILD_XYZ=ON -DXYZ_WITH_CAMERA=ON -DXYZ_OPENCV_SDK="$SDK" -DEVS_TEST_SHADER_FAILURE=ON -DBUILD_TESTING=ON -DEVS_PBO_EXPERIMENT=OFF -DEVS_SANITIZE=OFF > "$OUT/configure.log" 2>&1 || { tail -80 "$OUT/configure.log"; exit 1; }
cmake --build "$OUT/build" -j3 > "$OUT/build.log" 2>&1 || { tail -100 "$OUT/build.log"; exit 1; }
EGL_PLATFORM=surfaceless ctest --test-dir "$OUT/build" --output-on-failure | tee "$OUT/ctest.log"
cmake --install "$OUT/build" --prefix "$OUT/dist" > "$OUT/install.log"
BIN="$OUT/dist/bin/xyz_stabilizer"
sha256sum "$BIN" "$OUT/dist/lib/"*.so >> "$OUT/provenance.sha256"
ldd "$BIN" | tee "$OUT/ldd.txt"
if grep -q 'not found' "$OUT/ldd.txt"; then exit 1; fi
printf 'case,runtime_rc\n' > "$OUT/cases.csv"
run(){
    local name=$1 mode=$2 dump=$3 flag=0 rc=0
    [[ "$mode" != candidate ]] || flag=1
    echo "========== $name (dump=$dump) =========="
    vcgencmd measure_temp; vcgencmd get_throttled
    EVS_EXP05C1B1="$flag" EGL_PLATFORM=surfaceless timeout --signal=INT --kill-after=10s 180s "$BIN" replay \
      --video "$CAP/raw.mp4" --frames "$CAP/frames.csv" --imu "$CAP/imu.csv" --capture "$CAP/capture.json" \
      --profile "$PROFILE" --c01 "$C01" --layout stabilized --backend v3d --encoder hardware --i420 libyuv --pace realtime \
      --dump "$dump" --stamp no --output "$OUT/$name" > "$OUT/$name.runtime.log" 2>&1 || rc=$?
    cat "$OUT/$name.runtime.log"
    [[ ! -f "$OUT/$name/encoder.log" || "$mode" != candidate ]] || cat "$OUT/$name/encoder.log"
    printf '%s,%s\n' "$name" "$rc" >> "$OUT/cases.csv"
    if [[ "$rc" != 0 ]]; then return "$rc"; fi
}
run candidate_audit candidate yes
# Stop before timed runs if geometric or pixel regression exists.
python3 - "$REF" "$OUT/candidate_audit" <<'PY'
from pathlib import Path
import csv,hashlib,sys
r,c=map(Path,sys.argv[1:]); keys='frame_id sensor_ns observed_ns status reason phase output_index lookahead_sensor_ns lookahead_observed_ns valid_pixels qw qx qy qz sw sx sy sz h00 h01 h02 h10 h11 h12 h20 h21 h22'.split()
def read(p):
    with (p/'frames.csv').open() as f:return [[x[k] for k in keys] for x in csv.DictReader(f)]
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
assert len(read(c))==840 and read(r)==read(c),'lineage/pose/homography mismatch'
for f in ['preencode.bgra','valid.mask']:
    a,b=sha(r/f),sha(c/f);print(f, a, b, flush=True);assert a==b,f+' mismatch'
print('Full preencode and mask parity: PASS')
PY
run r1_reference reference no
run r1_candidate candidate no
run r2_candidate candidate no
run r2_reference reference no
rc=0; python3 "$OUT/verify.py" "$OUT" "$REF" "$BASE" || rc=$?
# Container remux for convenient playback, after all timing/verification. Raw files remain authoritative.
if [[ "$rc" == 0 ]]; then
    for name in r1_candidate r2_candidate; do
        ffmpeg -nostdin -v warning -n -r 30 -f h264 -i "$OUT/$name/stabilized.h264" -c:v copy -movflags +faststart "$OUT/$name/stabilized.mp4" > "$OUT/$name/remux.log" 2>&1 || echo "Optional MP4 remux failed: $name (raw H264 retained)"
    done
fi
cat "$OUT/cases.csv"; vcgencmd measure_temp; vcgencmd get_throttled
exit "$rc"
