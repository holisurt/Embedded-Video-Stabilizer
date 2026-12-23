# NICAM — live-ready C++ demo (Project 16)

This branch integrates the DEMO04 paired GPU-to-V4L2 DMA-BUF path into the native C++ tree. It retains the existing experimental camera-IMU profile, rotation-only quaternion algorithm, same crop, CPU rectification, and V3D shader. No EMA/asymmetric smoothing is enabled. RAW is left; STABILIZED is right. The 960×540 camera runs at nominal 30 fps; the paired encoded stream is 1920×540. FFmpeg muxes the already encoded H.264 into MPEG-TS without re-encoding.

## Quick start on the existing rig

Clone this branch on the Ubuntu laptop (a full clone, not shallow, allows the provenance check):

```bash
git clone --branch nicam-live-ready https://github.com/holisurt/Embedded-Video-Stabilizer.git NICAM-live-ready
cd NICAM-live-ready
bash scripts/nicam/verify_source.sh
```

If the Pi has no Internet on the Ethernet link, transfer the entire fresh clone (including .git) to a new directory on Pi. Run from the laptop parent of the clone:

```bash
scp -r NICAM-live-ready pi@10.42.0.2:~/
ssh pi@10.42.0.2
cd ~/NICAM-live-ready
bash scripts/nicam/build_pi.sh
```

The default SDK is the existing `~/project16-xyz-cpp/sdk/root`. If your SDK is elsewhere, run `NICAM_SDK=/absolute/path/to/sdk/root bash scripts/nicam/build_pi.sh`. A compatible C++20 toolchain, libcamera 0.8, OpenCV 4.10, EGL/GLES, libyuv, json-c, libcrypto and FFmpeg with the setts bitstream filter are required. See [SDK instructions](docs/XYZ_CPP_RUNTIME.md#build-on-raspberry-pi-4) if the SDK must be prepared. Build runs the six existing CTest contracts; no packages are installed by this wrapper. Do not run camera or encoder concurrently with another demo.

**Laptop terminal:** open the receiver before starting the sender (port 5610 must be free):

```bash
cd ~/NICAM-live-ready
bash scripts/nicam/view_live.sh
```

Use the actual path of the laptop clone if different. **Pi terminal:** choose L8, 30 seconds (keep the rig still until CAMERA_STARTED):

```bash
cd ~/NICAM-live-ready
bash scripts/nicam/run_live.sh 8 30
```

Choose `5 30` or `15 30` for the same binary with a different lookahead. Default is L8; L15 is the measured DEMO04 quality baseline. Optional `NICAM_ARM=copy` switches to the BGR4 Copy comparison path. The sender writes a fresh output directory under `~/project16-exp/results/NICAM_LIVE_READY`, including `sent.ts`, raw H.264, camera/IMU/pose/frame and encoder ledgers. The simple FFplay viewer is a display-only receiver; it is not the earlier byte-exact benchmark receiver and does not measure camera-to-screen latency.

Defaults: Pi 10.42.0.2, laptop 10.42.0.1, UDP 5610. Override `NICAM_PI_IP`, `NICAM_LAPTOP_IP`, `NICAM_PORT` (set the same port on viewer), `NICAM_OUTPUT` and `NICAM_C01` as needed. C01 defaults to the existing sealed directory `~/project16-xyz-cpp-crop-trial.qN3wlr/c01`. For a fresh setup, obtain the verified C01 bundle from the published release as described in [XYZ runtime docs](docs/XYZ_CPP_RUNTIME.md#prepare-the-release-inputs) and point NICAM_C01 to its validation directory. The runtime is rig-specific; **C02 remains FAIL** and the experimental R_CI and timing offset are not independently validated. Do not substitute arbitrary calibration or relax the manifest checks.

## Verified experiment and scope

The original Pi DEMO04 (L15, matched paired replay and one 30-second moving-camera run per arm) passed CTest 6/6, exact pre-encode and decoded replay parity 840/840, encoder drain, and byte-exact LAN transport. Both arms delivered 900/900 live frames. CPU process-tree usage normalized to one core: Copy 158.146%, Direct 133.854% (-15.36%); steady FPS 29.967 vs 30.020. Outside-lookahead encoder CAPTURE P95: 64.099 vs 52.693 ms (-17.79%). Direct full image readback and CPU encoder-buffer copy: 0/900 each; RAW crop/upload, compact validity count and possible internal driver copies remain. Sensor-to-encoder CAPTURE P50 574.929 ms at L15 excludes mux/network/display. The 500 ms nominal lookahead dominates this boundary; L8/L5 reduce future-frame wait, not necessarily identical video quality. The live motions differ. These are original DEMO04 measurements, not new measurements of this GitHub checkout. No live 720p30 or sensor-to-screen latency claim.

## Source layout and verification

- `native/xyz/pose.cpp`: unchanged timestamp association, quaternion smoothing and homography.
- `native/xyz/camera.cpp`: unchanged libcamera/IMU acquisition.
- `native/xyz/render.cpp`: paired composition, direct render and encoder/mux path.
- `native/warp.cpp`, `native/direct_api.h`, `native/direct_impl.hpp`: EGLImage import, GPU framebuffer, two panels and compact validity count.
- `native/xyz/dmabuf_encoder.hpp`: V4L2 DMA-BUF slots, QBUF/DQBUF, H.264 packets and audit.
- `scripts/nicam/`: source provenance check, build, live sender and viewer.
- `benchmarks/pi4_latency/exp05c1b2b/patch_live.py`: exact DEMO04 patch; the original B1/B2B scripts and headers remain in benchmarks.

`verify_source.sh` reconstructs the native tree from base commit dd3d22fc40c42b68e4728ce6efe922de84a73246, runs the original B1/B2B/DEMO04 patches in a temporary directory and compares every native source file. This branch contains the integrated source (no patches need to be applied during normal operation). The original DEMO04 build and tests were performed on the Pi; the new checkout and simplified launch scripts require a smoke test on the actual board. Keep the previous verified deployment as fallback. Raw captures, personal files and device logs are intentionally not in Git.

Full prior experimental runtime documentation: [docs/XYZ_CPP_RUNTIME.md](docs/XYZ_CPP_RUNTIME.md). Earlier commands there describe the legacy default encoder, not the NICAM wrapper's direct path.
