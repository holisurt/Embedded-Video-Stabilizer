# LAN roll preview operator handoff

This 20-second experiment branches from `phase3b-complete` at `a2273e7`. The sender uses the existing matched optical live workload with the screened native IMU and V3D libraries, the original approved roll axis and camera signature, the frozen −3 ms effective offset, 15-frame lookahead, 0.85 strength and 1.15× crop. It verifies the pinned native qualification and accepted headless chain, both native binaries and the screened FFmpeg executable. The existing READY dialogue, bias, camera, IMU continuity, GPU and thermal gates apply.

RAW and STABILIZED each retain 960×540 at nominal 30 FPS, in one 1920×540 composite. The sender uses libyuv I420, one H.264 stream at a target 4 Mb/s, MPEG-TS and UDP port 5600. Both queues hold at most 18 frames each to absorb the existing smoothing tail. The sender drops whole incoming pairs on overflow. It uses the existing bounded rawvideo writer and validates FFmpeg's hardware device log. This session produces LAN telemetry and sends the live stream.

## Deploy from the laptop

Use the Ethernet connection with laptop address `10.42.0.1/24` and Pi address `10.42.0.2/24`. The following assumes the existing `pi` account, strict SSH host trust for the Ethernet address and the original evidence directories from the HDMI handoff.

```bash
ip -4 route get 10.42.0.2
./scripts/deploy_pi_day3.sh pi@10.42.0.2 "$(git rev-parse experiment/lan-roll-preview)" --lan
ssh -F /dev/null -o StrictHostKeyChecking=yes pi@10.42.0.2
```

## Start the sender on the Pi

Open the new deployment path printed by the deploy command. Leave the rig stationary during bias, then follow the existing 4/12/4 second terminal cues. Wait at the sender's READY prompt before starting FFplay.

```bash
export PYTHONPATH=src EGL_PLATFORM=surfaceless
old=/home/pi/project16-day3/run.rT2PFvhW
out="outputs/lan-roll-$(date -u +%Y%m%dT%H%M%SZ)"
lan_args=(
  --workset /home/pi/project16-day3/run.fPaAxe3G/outputs/day3-20261215T143854Z
  --confirmed "$old/outputs/b04-fix-20261216T104611Z"
  --timing /home/pi/project16-day3/run.4YLvEb1H/outputs/native-timing-20261216T113648Z
  --accepted-headless /home/pi/project16-day3/run.PhWvQGQO/outputs/native-gpu-20261216T121501Z
  --library "$old/build/day3b/libevs_gpu.so"
  --imu-library "$old/build/day3b/libevs_imu.so"
  --approve-sha256 b9a2e1eec3f96da06f54cabf9d0490e57a558774e61d24388d3438fa5b189e5d
)
ip -4 route get 10.42.0.1
python3 -u scripts/lan_roll_preview.py "${lan_args[@]}" --output "$out"
```

The default is `h264_v4l2m2m`. If `lan-ffmpeg.log` identifies a hardware encoder failure, a fresh separately labeled operator trial can use the installed software encoder.

```bash
out="outputs/lan-roll-libx264-$(date -u +%Y%m%dT%H%M%SZ)"
python3 -u scripts/lan_roll_preview.py "${lan_args[@]}" --output "$out" --encoder libx264
```

## Start the receiver on the laptop

Use a second terminal in the laptop repository. Start the receiver, then enter `READY` on the Pi within a few seconds. FFplay binds to the laptop's Ethernet address, accepts the Pi source address and exits after ten seconds of UDP inactivity so the decoder can drain. Keep the window open through that drain for complete receiver metrics.

```bash
rx="outputs/lan-rx-$(date -u +%Y%m%dT%H%M%SZ)"
python3 -u scripts/receive_lan_roll.py "$rx"
cat "$rx/receiver-metrics.json"
```

## Evidence interpretation

- Pi `metrics.json` contains camera/GPU FPS, sequence gap and drop reconciliations, active IMU continuity, health and sensor-to-GPU timing for this exact LAN workload.
- Pi `lan-metrics.json` contains stage-specific drops and frame denominator, encoder input pipe accounting, sampled FFmpeg mux FPS and final mux frame count. Queue gaps use source frame IDs or sensor timestamps. `lan-frames.csv` and `lan-progress.csv` retain the observations. The sender gate requires the upstream PASS, at least 540 full encoder pipe writes out of 600, frame/byte reconciliation, a matching clean FFmpeg mux count and hardware identity for the hardware path.
- Laptop `receiver-metrics.json` gives FFplay filter FPS, timestamp gaps and missing CFR slots between the first and last decoded PTS. Steady metrics exclude the first and last 15 inter-frame observations. The full observation interval includes probing and the final UDP timeout/decoder drain. For a complete session, subtract `decoded_to_filter_frames` from the Pi `muxed_frames_ffmpeg_reported` to measure the mux-to-filter frame deficit including edge losses. A negative value signals a mismatched measurement. Keep this separate from source losses before mux.
- The Pi sensor-to-encoder-pipe latency uses `CLOCK_BOOTTIME` and includes the 15-frame lookahead plus local processing up to the last I420 byte written. Laptop timing uses its own `CLOCK_MONOTONIC`. Cross-device one-way and physical display latency are UNVERIFIED. FFplay filter counts measure decoded frames reaching the filter. The operator assesses display behavior separately.

```bash
# Pi
cat "$out/lan-outcome.json" "$out/lan-metrics.json"
(cd "$out" && sha256sum --strict -c SHA256SUMS)
```

## Verification

Pi hardware H.264, Ethernet delivery, thermal behavior and physical presentation are UNVERIFIED. The current scope ends with host verification and the operator commands. Phase 3C has not started.

| Host command | Status and evidence |
| --- | --- |
| `EVS_NATIVE_LIBRARY=/tmp/evs-lan-native-build/libevs_gpu.so EGL_PLATFORM=surfaceless ./scripts/smoke_test_host.sh` | PASS, exit 0. 89 unit tests, 33 passing integrations, one opt-in loopback skip and five SystemC events. |
| `cmake -S native -B /tmp/evs-lan-native-build -DEVS_TEST_SHADER_FAILURE=ON && cmake --build /tmp/evs-lan-native-build -j2 && ctest --test-dir /tmp/evs-lan-native-build --output-on-failure` | PASS, exit 0. Four native CTests. |
| `EVS_TEST_LAN_LOOPBACK=1 SDL_VIDEODRIVER=dummy PYTHONPATH=src python3 -m unittest discover -s tests/integration -p test_lan_roll_preview.py -v` | PASS, exit 0. Three tests. The synthetic 20-second localhost UDP run used FFmpeg/FFplay 8.0.1 and libx264. It muxed 600/600 and decoded 600/600 at the FFplay filter, with zero queue drops and zero missing PTS slots. Sampled mux FPS was 29.991 and steady filter FPS was 30.000. Synthetic timestamp to full I420 write averaged 2.794 ms. |
| `bash -n scripts/deploy_pi_day3.sh` and `git diff --check` | PASS, exit 0. |

The first synthetic UDP run with FFplay frame dropping enabled recorded 599/600 frames and one PTS gap. It failed the host frame-count assertion. The current FFplay command disables frame dropping for filter accounting. The final loopback automatically drained after a three-second test timeout. Its last two frames account for the 3.562-second maximum full-run filter observation gap. The steady maximum gap was 35.330 ms. The synthetic input starts at the pair callback and excludes the camera, IMU, GPU and smoothing window.

The experiment commit is the tip of `experiment/lan-roll-preview` at handoff. Its parent is the commit targeted by `phase3b-complete`. The original runtime, historical evidence and main ref were checked against their pre-task identities.
