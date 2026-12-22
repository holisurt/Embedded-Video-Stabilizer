#!/usr/bin/env bash
set -euo pipefail
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
PRE=${PRE_B1:-"$HOME/project16-exp/results/EXP05C1B1/run_20261221_141755_vNrg0y"}
B2A=${PRE_B2A:-"$HOME/project16-exp/results/EXP05C1B2A/run_20261221_144925_XOR4Yh"}
DEPLOY="$HOME/project16-xyz-cpp-crop-trial.qN3wlr"
PROFILE="$DEPLOY/source/configs/xyz-demo.json"
C01="$DEPLOY/c01"
CAP="$HOME/project16-xyz-cpp/capture-v2-retry"
REF="$PRE/candidate_audit"
mkdir -p "$HOME/project16-exp/results/EXP05C1B2B"
OUT=$(mktemp -d "$HOME/project16-exp/results/EXP05C1B2B/run_$(date +%Y%m%d_%H%M%S)_XXXXXX")
exec > >(tee "$OUT/summary.txt") 2>&1
trap 'rc=$?; echo "Exit: $rc | Results: $OUT"' EXIT
printf 'EXP05C1B2B | %s | %s\n' "$(date -Is)" "$OUT"
cp "$HERE"/{b1_encoder_reference.hpp,dmabuf_encoder.hpp,direct_api.h,direct_impl.hpp,patch.py,verify.py,exp05c1b2b.sh} "$OUT/"
cat > "$OUT/EXP05C1B2B.md" <<'MD'
# EXP05C.1b.2b - Encoder-owned GPU DMA-BUF integration; paired preliminary benchmark

Objective: integrate the shader validated in C1B2A into the four CMA slots allocated by the existing C1B1 V4L2 encoder. Keep original pose, calibration, lookahead, crop, rectification, CPU support mask and sampling interpolation. No FFmpeg encoder in either arm: same BGR4, 2 Mbps, GOP30, B=0, four raw slots, six capture slots, same drain worker and H264 output boundary. GPU import all four EGLImages once, acquire a free slot on render thread, render + glFinish, count actual stored alpha with a compact 8x8 tile pass, QBUF only after completion, then release on OUTPUT DQBUF. Worker independently drains CAPTURE/OUTPUT while GPU works. Direct timed raw slots are not CPU mapped. Full BGRA readback, CPU mask application, canvas copy, channel swizzle and CPU DMA-BUF copy are removed from the application path. Compact 120x68 RGBA8 count readback (32,640 bytes/frame, 1.57% of a BGRA image) remains to preserve exact valid_pixels; report this cost separately. No claim of zero internal driver copies, or zero GPU readback of any kind. CPU input and support mask uploads remain.

Audit: map actual GPU-produced encoder slot before QBUF, canonicalize RGBA to BGRA and extract alpha, count independently, dump all 840 frames and masks, rotate slot preference across all four slots. Compare full dump hashes and lineage with C1B1 audit, validate encoder IDs/timestamps/slots/bytes, decode and compare YUV with B1 BGR4 output. Stop before timed runs on any audit failure or review. Strict exact raw image/mask parity; decoded YUV screen (mean MAE <=1, abs mean signed difference <=1, max frame MAE <=4 each plane) follows same-input B0 screen. Exact decoded frames and hashes reported, not necessarily required since encoder may differ across runs. Audit not a benchmark. Then two paired paced replays, B1 copy vs B2B direct, reversed order. Same executable, same clocks and application-observed QBUF and CAPTURE endpoints. P50/P95/P99/max steady-frame timing, CPU (process tree one-core), RSS, slot wait, occupancy and decode parity. Direct warp_ns includes slot acquisition, support mask and compact counting; reference warp_ns includes CPU mask and full readback; compare end-to-end remaining-processing stages rather than adding percentiles. Direct readback_ns=0 denotes full image readback only, gpu_count_ns is nonzero. Direct pipe_ns=QBUF/lock wait, copy pipe_ns=slot+copy+QBUF. Audit rotates slots, timed uses B1 first-free policy. PASS requires exact lineage/valid counts in all runs, decoded 840 frames, complete raw/capture ledgers, quality screen and steady FPS >=29.7; improvement itself is not guaranteed. C02 remains FAIL. No live, paired layout, network, physical display timing, or changes to original source/previous evidence.
MD
python3 - "$PRE" "$B2A" <<'PY'
import json,sys
from pathlib import Path
p,a=map(Path,sys.argv[1:]);b=json.loads((p/'verification.json').read_text());v=json.loads((a/'verification.json').read_text())
assert b['status']=='PASS' and v['status']=='PASS' and v['exact_frames']==840 and v['different_bytes']==0 and v['mask_mismatch']==0
print('C1B1 and C1B2A EXACT verification PASS')
PY
sha256sum --strict -c "$PRE/provenance.sha256" > "$OUT/b1_provenance_check.log" || { cat "$OUT/b1_provenance_check.log"; exit 1; }
sha256sum --strict -c "$B2A/provenance.sha256" > "$OUT/b2a_provenance_check.log" || { cat "$OUT/b2a_provenance_check.log"; exit 1; }
(cd "$C01"; printf '%s  SHA256SUMS\n' 08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
(cd "$CAP"; printf '%s  SHA256SUMS\n' 29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad | sha256sum -c -; sha256sum --strict -c SHA256SUMS)
cmp "$PROFILE" "$REF/profile.json"
printf '%s  %s\n' b13e21c7581386624533c1c8b303411e5f5ca72b7d143a877b9deac43c2947c5 "$REF/preencode.bgra" b27decd8027cb08e3e184b3accc8ac5a2908517ffef97e2ef1b275a80eb60fe9 "$REF/valid.mask" | sha256sum -c -
test -s "$REF/stabilized.h264"
python3 -c 'import numpy'
for cmd in cmake g++ ffmpeg ffprobe timeout; do command -v "$cmd"; done
if command -v fuser >/dev/null && fuser /dev/video11 >/dev/null 2>&1; then echo 'Encoder busy'; exit 1; fi
avail=$(df -Pk "$OUT" | awk 'NR==2{print $4}'); test "$avail" -gt 5000000 || { echo 'Need at least 5 GB free (audit dumps + transient decoded video)'; exit 1; }
SDK=${SDK:-$(sed -n 's/^XYZ_OPENCV_SDK:PATH=//p' "$PRE/build/CMakeCache.txt" | head -1)}
SDK=${SDK:-$HOME/project16-xyz-cpp/sdk/root}
test -d "$SDK/usr/include/opencv4" || { echo "SDK missing: $SDK"; exit 1; }
export PKG_CONFIG_PATH="$SDK/usr/lib/$(gcc -print-multiarch)/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
export PKG_CONFIG_SYSROOT_DIR="$SDK"
echo "SDK=$SDK"
mkdir -p "$OUT/source"; cp -a "$PRE/source/native" "$OUT/source/native"
(cd "$PRE/source/native"; find . -type f -print0 | sort -z | xargs -0 sha256sum) > "$OUT/previous_native.sha256"
(cd "$OUT/source/native"; sha256sum --strict -c "$OUT/previous_native.sha256") > "$OUT/source_copy_check.log"
(cd "$OUT/source/native"; grep -v '  ./xyz/render.cpp$' "$PRE/original_native.sha256" | sha256sum --strict -c -) > "$OUT/original_native_check.log"
cmp "$OUT/source/native/xyz/dmabuf_encoder.hpp" "$OUT/b1_encoder_reference.hpp"
for f in warp.cpp xyz/render.cpp xyz/dmabuf_encoder.hpp; do test -f "$OUT/source/native/$f" && test ! -L "$OUT/source/native/$f"; done
cp "$OUT"/{direct_api.h,direct_impl.hpp} "$OUT/source/native/"
cp "$OUT/dmabuf_encoder.hpp" "$OUT/source/native/xyz/"
python3 "$OUT/patch.py" "$OUT/source/native"
for f in warp.cpp xyz/render.cpp xyz/dmabuf_encoder.hpp; do diff -u "$PRE/source/native/$f" "$OUT/source/native/$f" || test "$?" = 1; done > "$OUT/integration.patch"
(cd "$OUT/source/native"; grep -Ev '  \./(warp.cpp|xyz/render.cpp|xyz/dmabuf_encoder.hpp)$' "$OUT/previous_native.sha256" | sha256sum --strict -c -) > "$OUT/unchanged_native_check.log"
cmake -S "$OUT/source/native" -B "$OUT/build" -DCMAKE_BUILD_TYPE=Release -DEVS_BUILD_XYZ=ON -DXYZ_WITH_CAMERA=ON -DXYZ_OPENCV_SDK="$SDK" -DEVS_TEST_SHADER_FAILURE=ON -DBUILD_TESTING=ON -DEVS_PBO_EXPERIMENT=OFF -DEVS_SANITIZE=OFF > "$OUT/configure.log" 2>&1 || { tail -80 "$OUT/configure.log"; exit 1; }
cmake --build "$OUT/build" -j3 > "$OUT/build.log" 2>&1 || { tail -100 "$OUT/build.log"; exit 1; }
EGL_PLATFORM=surfaceless ctest --test-dir "$OUT/build" --output-on-failure | tee "$OUT/ctest.log"
cmake --install "$OUT/build" --prefix "$OUT/dist" > "$OUT/install.log"
BIN="$OUT/dist/bin/xyz_stabilizer"
sha256sum "$BIN" "$OUT/dist/lib/"*.so "$OUT/source/native/warp.cpp" "$OUT/source/native/xyz/render.cpp" "$OUT/source/native/xyz/dmabuf_encoder.hpp" "$OUT"/{direct_api.h,direct_impl.hpp,patch.py,verify.py,exp05c1b2b.sh} "$PROFILE" "$REF/frames.csv" "$REF/stabilized.h264" > "$OUT/provenance.sha256"
printf 'case,runtime_rc\n' > "$OUT/cases.csv"
run(){
    local name=$1 flag=$2 dump=$3 rc=0
    echo "========== $name (B2B=$flag dump=$dump) =========="
    vcgencmd measure_temp; vcgencmd get_throttled
    EVS_EXP05C1B1=1 EVS_EXP05C1B2B="$flag" EGL_PLATFORM=surfaceless timeout --signal=INT --kill-after=10s 240s "$BIN" replay \
      --video "$CAP/raw.mp4" --frames "$CAP/frames.csv" --imu "$CAP/imu.csv" --capture "$CAP/capture.json" \
      --profile "$PROFILE" --c01 "$C01" --layout stabilized --backend v3d --encoder hardware --i420 libyuv --pace realtime \
      --dump "$dump" --stamp no --output "$OUT/$name" > "$OUT/$name.runtime.log" 2>&1 || rc=$?
    cat "$OUT/$name.runtime.log"
    if [[ -f "$OUT/$name/encoder.log" ]]; then cat "$OUT/$name/encoder.log"; fi
    printf '%s,%s\n' "$name" "$rc" >> "$OUT/cases.csv"
    return "$rc"
}
run direct_audit 1 yes
python3 "$OUT/verify.py" "$OUT" "$REF" --audit-only
printf '\nAudit gate PASS: actual encoder DMA-BUF, all 840 frames, all four slots\n'
run r1_copy 0 no
run r1_direct 1 no
run r2_direct 1 no
run r2_copy 0 no
rc=0
python3 "$OUT/verify.py" "$OUT" "$REF" || rc=$?
vcgencmd measure_temp; vcgencmd get_throttled
cat "$OUT/cases.csv"
exit "$rc"
