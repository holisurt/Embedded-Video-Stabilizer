# Python XYZ demo

`scripts.experimental_xyz` runs the experimental live camera and MPU6050 demo. The commands below use the original experimental profile with +23 ms and 1.12× crop. The published `v2-xyz-demo` launcher uses +18 ms and 1.24× crop on the same Python path. The [C++ runbook](XYZ_CPP_RUNTIME.md#roll-back-to-the-python-xyz-demo) gives the launcher-based rollback on UDP 5600/5601.

Use the original experimental profile from the deployed release directory. The measured workflow requires a verified independent holdout.

The sender checks the accepted C01 manifest and the actual camera mode and scaler crop. The camera uses 960×540 at 30 FPS with a fixed 9000 µs request and automatic gain. A fresh qualified bias window follows the one-second gyro warmup. Each camera SensorTimestamp is associated with native IMU observations on CLOCK_BOOTTIME by `t_camera = t_imu + 23000000 ns`. Bias-corrected native gyro vectors are mapped by the exact profile R_CI. The camera-frame integrator and clipped ±15-frame smoother use the same math as the offline XYZ path. Gaps at or above 10 ms, invalid observations and missing IMU IDs split that history. Unsupported frames receive a ledger decision without an encoded STABILIZED label.

The camera consumer rectifies to the original C01 K. The V3D render lane applies the 1.12× rotation warp and tracks supported pixels. The paired layout places the original RAW acquisition and the stabilized image in one 1920×540 H.264 frame. The direct layout sends one 960×540 STABILIZED view. Both embed `EXPERIMENTAL XYZ` and a source ID. The audit checks machine-readable IDs embedded in each panel after decoding the received TS. The original Phase 3B roll entry point keeps its existing controls and transport.

The primary live demo uses `--layout stabilized`. Use `--layout paired` to show RAW and STABILIZED side by side. Both use the same profile. The packaged offline two-panel clip gives a 28-second comparison with the full motion sequence. [Submission evidence and downloads](../reports/evidence/project16-demo/README.md)

## Terminal 1 · Laptop receiver

Use the Ethernet link with laptop `10.42.0.1` and Pi `10.42.0.2`. From the repository root on the laptop, start the receiver before the sender and wait for `READY 10.42.0.1:5600`.

```bash
PYTHONPATH=src:. python3 -m scripts.experimental_xyz receive \
  --bind-ip 10.42.0.1 --source-ip 10.42.0.2 --port 5600 --preview-port 5601 \
  --expected-frames 420 --output outputs/experimental-xyz-$(date -u +%Y%m%dT%H%M%SZ)-receiver
```

## Terminal 2 · Laptop live window

Open FFplay on loopback UDP port 5601:

```bash
ffplay -hide_banner -loglevel warning -flags low_delay -probesize 32768 \
  -analyzeduration 100000 -sync ext -window_title "EXPERIMENTAL XYZ" \
  -x 1280 -y 360 'udp://127.0.0.1:5601?fifo_size=4096&overrun_nonfatal=1'
```

Use `q` to close the viewer. The receiver closes after the sender stops and the UDP idle window elapses. The live decoder and TS file observe the original Ethernet stream, with an optional copy forwarded to FFplay over loopback.

## Terminal 3 · Pi sender

Connect to the demonstrated deployment:

```bash
ssh -tt pi@10.42.0.2
cd /home/pi/project16-day3/experimental-xyz.pNSrKVqQ
```

Select the single experimental XYZ profile from the release directory and run the sender.

```bash
profiles=(./*-XYZ-experimental-profile.json)
test "${#profiles[@]}" -eq 1 && test -f "${profiles[0]}" || exit 1
PYTHONPATH=src:. PYTHONDONTWRITEBYTECODE=1 EGL_PLATFORM=surfaceless EVS_I420_BACKEND=libyuv \
  python3 -m scripts.experimental_xyz send --profile "${profiles[0]}" \
  --c01 c01/validation --library build/day3b/libevs_gpu.so --imu-lib build/day3b/libevs_imu.so \
  --layout stabilized --source-ip 10.42.0.2 --destination-ip 10.42.0.1 --port 5600 \
  --seconds 14 --start-delay 14 --output outputs/experimental-xyz-$(date -u +%Y%m%dT%H%M%SZ)-sender
```

After receiver READY, wait for `CUE BIAS_STATIONARY` and hold the rig still through bias collection. After `CUE CAMERA_STARTED`, rotate gently when the sender cues `ROLL`, `PITCH` and `YAW` at 2, 5 and 8 seconds of capture. The sender stops after 420 captured frames. Ctrl-C in the foreground sender stops the demo and preserves available logs. FFplay closes with `q`. The receiver exits after the UDP stream goes idle. Ctrl-C also stops a receiver still waiting for its first packet.

For side-by-side presentation, repeat with fresh output paths and change the sender flag to `--layout paired`.

## If the live window stays blank

1. Check terminal 1 for `READY 10.42.0.1:5600`, confirm the Ethernet IPs and look for incoming traffic in the receiver output. Check FFplay is listening on loopback `5601`.
2. Check the sender's submitted frame count and `metrics.json`. After the receiver exits, check `received.ts` and its decoded count. A nonempty TS can be examined without the live window.

   ```bash
   ffprobe -v error -select_streams v:0 -count_frames \
     -show_entries stream=codec_name,width,height,nb_read_frames path/to/received.ts
   ```

3. If the sender stalls at camera startup, stop it before checking the camera on the Pi:

   ```bash
   timeout 10s rpicam-hello --list-cameras
   ```

   If the listing times out, reboot the Pi through the normal operator procedure. Verify the IMX219 is listed after reboot before restarting the demo from terminal 1.

The nominal lookahead is 15 frames / 30 FPS = 500 ms before processing and presentation. Sender latency uses Pi CLOCK_BOOTTIME from camera sensor timestamp to completed encoder pipe submission. The receiver records local UDP return and decoder observation, and computes observed steady decode rate with the first and last 15 observations excluded. Display and cross-host latency require an independent measurement.
