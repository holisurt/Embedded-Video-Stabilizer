#!/usr/bin/env bash
set -euo pipefail
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
PRE="$HOME/project16-exp/results/EXP05C1B1/run_20261221_141755_vNrg0y"
DEPLOY="$HOME/project16-xyz-cpp-crop-trial.qN3wlr"
PROFILE="$DEPLOY/source/configs/xyz-demo.json"
C01="$DEPLOY/c01"
CAP="$HOME/project16-xyz-cpp/capture-v2-retry"
REF="$PRE/candidate_audit"
mkdir -p "$HOME/project16-exp/results/EXP05C1B2A"
OUT=$(mktemp -d "$HOME/project16-exp/results/EXP05C1B2A/run_$(date +%Y%m%d_%H%M%S)_XXXXXX")
exec > >(tee "$OUT/summary.txt") 2>&1
trap 'rc=$?; echo "Exit: $rc | Results: $OUT"' EXIT
printf 'EXP05C1B2A | %s | %s\n' "$(date -Is)" "$OUT"
cp "$HERE"/{audit_api.h,audit_impl.hpp,patch.py,verify.py,exp05c1b2a.sh} "$OUT/"
cat > "$OUT/EXP05C1B2A.md" <<'MD'
# EXP05C.1b.2a - Direct GPU warp into CMA: exact pixel audit

Objective: validate the GPU output boundary before replacing the original readback and CPU copy. Use the original V3D homography shader with only two additions: sample the ORIGINAL CPU rectification support mask at integer destination pixels; swizzle BGR to RGB for the previously validated ABGR8888/BGR4 byte pairing. Original projection, epsilon, texture coordinates, interpolation and CPU pose/rectification unchanged. Render directly to a scratch EGLImage backed by a CMA DMA-BUF, glFinish, then map/synchronize for CPU audit only. Compare all four actual stored bytes (after channel reorder), final alpha/validity mask and valid counts for all 840 frames against the existing Warper::apply path. This scratch buffer is not submitted to V4L2; existing C1B1 copy encoder still receives original CPU output. Do not interpret audit runtime as optimized throughput or latency. The audit performs duplicate rendering and memory reads deliberately. PASS requires exact pixel and mask equality, frame lineage, original-path dump SHA-256, and complete runtime/encoder ledgers. REVIEW on any pixel difference (do not relax tolerance or integrate silently). No change to original source, calibration, pose, crop, previous runs or C02 status. Stabilized 960x540 only, no stamp, camera, network or display. Next step, only after PASS: reuse this shader logic with encoder-owned DMA-BUF slots and validate actual encoding, remove readback from measured path.
MD
python3 - "$PRE" <<'PY'
import json,sys
from pathlib import Path
p=Path(sys.argv[1]);v=json.loads((p/'verification.json').read_text());assert v['status']=='PASS',v['status']
print('C1B1 verification PASS')
PY
sha256sum --strict -c "$PRE/provenance.sha256" > "$OUT/previous_provenance_check.log" || { cat "$OUT/previous_provenance_check.log"; exit 1; }
(cd "$C01"; printf '%s  SHA256SUMS\n' 08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
(cd "$CAP"; printf '%s  SHA256SUMS\n' 29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
cmp "$PROFILE" "$REF/profile.json"
printf '%s  %s\n' b13e21c7581386624533c1c8b303411e5f5ca72b7d143a877b9deac43c2947c5 "$REF/preencode.bgra" b27decd8027cb08e3e184b3accc8ac5a2908517ffef97e2ef1b275a80eb60fe9 "$REF/valid.mask" | sha256sum -c -
if command -v fuser >/dev/null && fuser /dev/video11 >/dev/null 2>&1; then echo 'Encoder busy'; exit 1; fi
avail=$(df -Pk "$OUT" | awk 'NR==2{print $4}'); test "$avail" -gt 4000000 || { echo 'Need at least 4 GB free'; exit 1; }
SDK=${SDK:-$(sed -n 's/^XYZ_OPENCV_SDK:PATH=//p' "$PRE/build/CMakeCache.txt" | head -1)}
SDK=${SDK:-$HOME/project16-xyz-cpp/sdk/root}
test -d "$SDK/usr/include/opencv4" || { echo "SDK missing: $SDK"; exit 1; }
export PKG_CONFIG_PATH="$SDK/usr/lib/$(gcc -print-multiarch)/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
export PKG_CONFIG_SYSROOT_DIR="$SDK"
echo "SDK=$SDK"
mkdir -p "$OUT/source"; cp -a "$PRE/source/native" "$OUT/source/native"
(cd "$PRE/source/native"; find . -type f -print0 | sort -z | xargs -0 sha256sum) > "$OUT/previous_native.sha256"
(cd "$OUT/source/native"; sha256sum --strict -c "$OUT/previous_native.sha256") > "$OUT/source_copy_check.log"
# Ensure previous native source has not drifted from original except verified C1B1 render patch and encoder header.
(cd "$OUT/source/native"; grep -v '  ./xyz/render.cpp$' "$PRE/original_native.sha256" | sha256sum --strict -c -) > "$OUT/original_native_check.log"
cmp "$OUT/source/native/xyz/dmabuf_encoder.hpp" "$PRE/dmabuf_encoder.hpp"
cp "$OUT"/{audit_api.h,audit_impl.hpp} "$OUT/source/native/"
for f in warp.cpp xyz/render.cpp; do test -f "$OUT/source/native/$f" && test ! -L "$OUT/source/native/$f"; done
python3 "$OUT/patch.py" "$OUT/source/native"
for f in warp.cpp xyz/render.cpp; do diff -u "$PRE/source/native/$f" "$OUT/source/native/$f" || test "$?" = 1; done > "$OUT/audit.patch"
(cd "$OUT/source/native"; grep -Ev '  \./(warp.cpp|xyz/render.cpp)$' "$OUT/previous_native.sha256" | sha256sum --strict -c -) > "$OUT/unchanged_native_check.log"
cmake -S "$OUT/source/native" -B "$OUT/build" -DCMAKE_BUILD_TYPE=Release -DEVS_BUILD_XYZ=ON -DXYZ_WITH_CAMERA=ON -DXYZ_OPENCV_SDK="$SDK" -DEVS_TEST_SHADER_FAILURE=ON -DBUILD_TESTING=ON -DEVS_PBO_EXPERIMENT=OFF -DEVS_SANITIZE=OFF > "$OUT/configure.log" 2>&1 || { tail -80 "$OUT/configure.log"; exit 1; }
cmake --build "$OUT/build" -j3 > "$OUT/build.log" 2>&1 || { tail -100 "$OUT/build.log"; exit 1; }
EGL_PLATFORM=surfaceless ctest --test-dir "$OUT/build" --output-on-failure | tee "$OUT/ctest.log"
cmake --install "$OUT/build" --prefix "$OUT/dist" > "$OUT/install.log"
BIN="$OUT/dist/bin/xyz_stabilizer"
sha256sum "$BIN" "$OUT/dist/lib/"*.so "$OUT/source/native/warp.cpp" "$OUT/source/native/xyz/render.cpp" "$OUT"/{audit_api.h,audit_impl.hpp,patch.py,verify.py} "$PROFILE" "$REF/frames.csv" > "$OUT/provenance.sha256"
vcgencmd measure_temp; vcgencmd get_throttled
rc=0
EVS_EXP05C1B1=1 EVS_EXP05C1B2A=1 EGL_PLATFORM=surfaceless timeout --signal=INT --kill-after=10s 240s "$BIN" replay \
 --video "$CAP/raw.mp4" --frames "$CAP/frames.csv" --imu "$CAP/imu.csv" --capture "$CAP/capture.json" \
 --profile "$PROFILE" --c01 "$C01" --layout stabilized --backend v3d --encoder hardware --i420 libyuv --pace realtime \
 --dump yes --stamp no --output "$OUT/audit" > "$OUT/audit.runtime.log" 2>&1 || rc=$?
cat "$OUT/audit.runtime.log"; if [[ -f "$OUT/audit/encoder.log" ]]; then cat "$OUT/audit/encoder.log"; fi
[[ "$rc" == 0 ]] || exit "$rc"
python3 "$OUT/verify.py" "$OUT" "$REF" || rc=$?
vcgencmd measure_temp; vcgencmd get_throttled
exit "$rc"
