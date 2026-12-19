#!/usr/bin/env bash
# Extract matching distro development headers in a local directory. No packages are installed.
set -euo pipefail

if [[ $# -ne 2 || ( "$1" != host && "$1" != pi ) ]]; then
    echo "Usage: $0 host|pi NEW_SDK_DIRECTORY" >&2
    exit 2
fi
profile=$1
mkdir -- "$2"
cd -- "$2"
triplet=$(gcc -print-multiarch)
packages=(libopencv-core-dev libopencv-imgproc-dev libopencv-calib3d-dev libopencv-features2d-dev
          libopencv-flann-dev libjson-c-dev)
sonames=(libopencv_core.so.410 libopencv_imgproc.so.410 libopencv_calib3d.so.410 libjson-c.so.5)
if [[ "$profile" == pi ]]; then
    packages+=(libcamera-dev libyuv-dev libegl-dev libgles-dev libgl-dev)
    packages+=(libssl-dev)
    sonames+=(libcrypto.so.3 libcamera.so.0.8 libcamera-base.so.0.8 libyuv.so.0 libEGL.so.1 libGLESv2.so.2 libGL.so.1)
fi

apt-get download "${packages[@]}"
for package in ./*.deb; do
    dpkg-deb -x "$package" root
done
for soname in "${sonames[@]}"; do
    runtime="/usr/lib/$triplet/$soname"
    test -r "$runtime" || { echo "Missing matching distro runtime $runtime" >&2; exit 1; }
    ln -s "$runtime" "root/usr/lib/$triplet/$soname"
done
printf 'SDK %s/root\n' "$PWD"
