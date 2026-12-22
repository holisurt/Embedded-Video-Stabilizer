#!/usr/bin/env bash
set -euo pipefail
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
BASE=${PRE_B2B:-"$HOME/project16-exp/results/EXP05C1B2B/run_20261221_152847_xrQ6ZG"}
REG=${PRE_B3:-"$HOME/project16-exp/results/EXP05C1B3/run_20261221_155927_ycjnenw0"}
RECT=${PRE_C2A:-"$HOME/project16-exp/results/EXP05C2A/run_20261222_124332_aLTyRM"}
DEPLOY="$HOME/project16-xyz-cpp-crop-trial.qN3wlr"
PROFILE="$DEPLOY/source/configs/xyz-demo.json"; C01="$DEPLOY/c01"; CAP="$HOME/project16-xyz-cpp/capture-v2-retry"
REF="$BASE/direct_audit"
mkdir -p "$HOME/project16-exp/results/EXP05C2B"
OUT=$(mktemp -d "$HOME/project16-exp/results/EXP05C2B/run_$(date +%Y%m%d_%H%M%S)_XXXXXX")
exec > >(tee "$OUT/summary.txt") 2>&1
trap 'rc=$?; echo "Exit: $rc | Results: $OUT"' EXIT
printf 'EXP05C2B | %s | %s\n' "$(date -Is)" "$OUT"
cp "$HERE"/{patch.py,verify.py,exp05c2b.sh,README.md} "$OUT/"
cp "$HERE/README.md" "$OUT/EXP05C2B.md"
python3 - "$BASE" "$REG" "$RECT" <<'PY'
import json,sys
from pathlib import Path
for p in map(Path,sys.argv[1:]):assert json.loads((p/'verification.json').read_text())['status']=='PASS',p
v=json.loads((Path(sys.argv[3])/'verification.json').read_text());assert v['exact_frames']==840 and v['different_bytes']==0 and v['invalid_nonzero_bytes']==0
print('B2B, B3 and C2A EXACT verification PASS')
PY
for p in "$BASE" "$RECT"; do sha256sum --strict -c "$p/provenance.sha256" > "$OUT/$(basename "$p").provenance.log"; done
(cd "$C01"; printf '%s  SHA256SUMS\n' 08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
(cd "$CAP"; printf '%s  SHA256SUMS\n' 29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
cmp "$PROFILE" "$REF/profile.json"
printf '%s  %s\n' b13e21c7581386624533c1c8b303411e5f5ca72b7d143a877b9deac43c2947c5 "$REF/preencode.bgra" b27decd8027cb08e3e184b3accc8ac5a2908517ffef97e2ef1b275a80eb60fe9 "$REF/valid.mask" | sha256sum -c -
mkdir "$OUT/maps"
cp "$RECT"/{map1.bin,map2.bin,invalid.bin} "$OUT/maps/"
(cd "$OUT/maps"; printf '%s  %s\n' 6fde962cd9eebcb0e64d7ea164bb0cd2b7fcee39610560c760c20ec1c155f23b map1.bin 3033d0bd768c3f68a45cf4dc91c3946cb8ec6aacfbe7bb2aecda437d2d8bbb74 map2.bin 26471ea616dccd0780ca980388c0c54b2b0b20a9f4b5f35fcbd0e92b50e9c640 invalid.bin | sha256sum -c -)
cp "$RECT/probe.cpp" "$OUT/c2a_probe.cpp"
python3 -c 'import numpy'
for cmd in cmake gcc g++ ffmpeg ffprobe timeout; do command -v "$cmd"; done
if command -v fuser >/dev/null && fuser /dev/video11 >/dev/null 2>&1; then echo 'Encoder busy'; exit 1; fi
avail=$(df -Pk "$OUT" | awk 'NR==2{print $4}'); test "$avail" -gt 5000000 || { echo 'Need at least 5 GB free'; exit 1; }
SDK=${SDK:-$(sed -n 's/^XYZ_OPENCV_SDK:PATH=//p' "$BASE/build/CMakeCache.txt" | head -1)}
SDK=${SDK:-$HOME/project16-xyz-cpp/sdk/root}; test -d "$SDK/usr/include/opencv4"
export PKG_CONFIG_PATH="$SDK/usr/lib/$(gcc -print-multiarch)/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
export PKG_CONFIG_SYSROOT_DIR="$SDK"
echo "SDK=$SDK"
mkdir -p "$OUT/source"; cp -a "$BASE/source/native" "$OUT/source/native"
(cd "$BASE/source/native"; find . -type f -print0 | sort -z | xargs -0 sha256sum) > "$OUT/previous_native.sha256"
(cd "$OUT/source/native"; sha256sum --strict -c "$OUT/previous_native.sha256") > "$OUT/source_copy_check.log"
for f in warp.cpp direct_api.h direct_impl.hpp xyz/main.cpp xyz/render.cpp; do test -f "$OUT/source/native/$f" && test ! -L "$OUT/source/native/$f"; done
python3 "$OUT/patch.py" "$OUT/source/native" "$OUT/c2a_probe.cpp"
for f in warp.cpp direct_api.h direct_impl.hpp xyz/main.cpp xyz/render.cpp; do diff -u "$BASE/source/native/$f" "$OUT/source/native/$f" || test "$?" = 1; done > "$OUT/integration.patch"
(cd "$OUT/source/native"; grep -Ev '  \./(warp.cpp|direct_api.h|direct_impl.hpp|xyz/main.cpp|xyz/render.cpp)$' "$OUT/previous_native.sha256" | sha256sum --strict -c -) > "$OUT/unchanged_native_check.log"
cmake -S "$OUT/source/native" -B "$OUT/build" -DCMAKE_BUILD_TYPE=Release -DEVS_BUILD_XYZ=ON -DXYZ_WITH_CAMERA=ON -DXYZ_OPENCV_SDK="$SDK" -DEVS_TEST_SHADER_FAILURE=ON -DBUILD_TESTING=ON -DEVS_PBO_EXPERIMENT=OFF -DEVS_SANITIZE=OFF > "$OUT/configure.log" 2>&1 || { tail -80 "$OUT/configure.log"; exit 1; }
EGL_PLATFORM=surfaceless cmake --build "$OUT/build" -j3 > "$OUT/build.log" 2>&1 || { tail -100 "$OUT/build.log"; exit 1; }
EGL_PLATFORM=surfaceless ctest --test-dir "$OUT/build" --output-on-failure | tee "$OUT/ctest.log"
cmake --install "$OUT/build" --prefix "$OUT/dist" > "$OUT/install.log"
BIN="$OUT/dist/bin/xyz_stabilizer"
sha256sum "$BIN" "$OUT/dist/lib/"*.so "$OUT/source/native/warp.cpp" "$OUT/source/native/direct_api.h" "$OUT/source/native/direct_impl.hpp" "$OUT/source/native/xyz/main.cpp" "$OUT/source/native/xyz/render.cpp" "$OUT/source/native/xyz/dmabuf_encoder.hpp" "$OUT"/{patch.py,verify.py,c2a_probe.cpp,exp05c2b.sh} "$OUT/maps/"*.bin "$PROFILE" "$REF/frames.csv" "$REF/stabilized.h264" > "$OUT/provenance.sha256"
printf 'case,runtime_rc\n' > "$OUT/cases.csv"
run(){
    local name=$1 mode=$2 dump=$3 rc=0 maps=''
    if [[ "$mode" == gpu ]]; then maps="$OUT/maps"; fi
    echo "========== $name ($mode rectification dump=$dump) =========="
    { vcgencmd measure_temp; vcgencmd get_throttled; } | tee -a "$OUT/thermal.txt"
    EVS_EXP05C1B1=1 EVS_EXP05C1B2B=1 EVS_EXP05C2B_MAPS="$maps" EGL_PLATFORM=surfaceless timeout --signal=INT --kill-after=10s 300s "$BIN" replay \
      --video "$CAP/raw.mp4" --frames "$CAP/frames.csv" --imu "$CAP/imu.csv" --capture "$CAP/capture.json" \
      --profile "$PROFILE" --c01 "$C01" --layout stabilized --backend v3d --encoder hardware --i420 libyuv --pace realtime \
      --dump "$dump" --stamp no --output "$OUT/$name" > "$OUT/$name.runtime.log" 2>&1 || rc=$?
    cat "$OUT/$name.runtime.log"
    if [[ -f "$OUT/$name/encoder.log" ]]; then cat "$OUT/$name/encoder.log"; fi
    printf '%s,%s\n' "$name" "$rc" >> "$OUT/cases.csv"
    return "$rc"
}
run direct_audit gpu yes
python3 "$OUT/verify.py" "$OUT" "$REF" --audit-only
printf '\nAudit gate PASS: exact pixels/mask/decoded output on actual encoder DMA-BUF\n'
run r1_cpu cpu no
run r1_gpu gpu no
run r2_gpu gpu no
run r2_cpu cpu no
rc=0
python3 "$OUT/verify.py" "$OUT" "$REF" || rc=$?
{ vcgencmd measure_temp; vcgencmd get_throttled; } | tee -a "$OUT/thermal.txt"
cat "$OUT/cases.csv"
# Package only compact evidence, not source/build/raw dumps/bitstreams.
python3 - "$OUT" <<'PY'
from pathlib import Path
import zipfile,sys
p=Path(sys.argv[1]);dest=p/'EXP05C2B-evidence.zip'
with zipfile.ZipFile(dest,'w',zipfile.ZIP_DEFLATED) as z:
    for f in p.iterdir():
        if f.is_file() and f.suffix in ('.csv','.json','.md','.log','.txt','.sha256','.patch'):z.write(f,f.name)
    for name in ('direct_audit','r1_cpu','r1_gpu','r2_gpu','r2_cpu'):
        for f in (p/name).glob('*'):
            if f.is_file() and f.suffix in ('.csv','.json','.txt','.log'):z.write(f,str(f.relative_to(p)))
print('Evidence:',dest)
PY
exit "$rc"
