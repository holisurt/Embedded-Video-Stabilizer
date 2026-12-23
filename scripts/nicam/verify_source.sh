#!/usr/bin/env bash
# Reconstruct the tested DEMO04 native tree from its exact checked-in patches.
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "$0")/../.." && pwd)
BASE=dd3d22fc40c42b68e4728ce6efe922de84a73246
B1="$ROOT/benchmarks/pi4_latency/exp05c1b1"
B2="$ROOT/benchmarks/pi4_latency/exp05c1b2b"
TMP=$(mktemp -d)
trap 'rm -rf -- "$TMP"' EXIT
git -C "$ROOT" archive "$BASE" native | tar -xf - -C "$TMP"
python3 "$B1/patch_runtime.py" "$TMP/native/xyz/render.cpp"
cp "$B2/dmabuf_encoder.hpp" "$TMP/native/xyz/"
cp "$B2/direct_api.h" "$B2/direct_impl.hpp" "$TMP/native/"
python3 "$B2/patch.py" "$TMP/native"
python3 "$B2/patch_live.py" "$TMP/native"
diff -ru "$TMP/native" "$ROOT/native"
echo 'PASS: checked-in native tree matches the original B1/B2B/DEMO04 patches.'
