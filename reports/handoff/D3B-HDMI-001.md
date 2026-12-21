# D3B-HDMI-001 · Asynchronous HDMI preview

## Preserved results

The host verified **91 files across seven original seals** from the operator's Pi workset `native-gpu-20261216T121501Z` at `3bc8010865f649c1ae44ebfa0b61f636ed0de36d`. This includes the original failed preview seal `855729b82cf89cc14431c1b98b44658c22b9c07f369a7ca5d74560b37559152d`. The six accepted headless stages have matching qualification context, original library identities and exact predecessor links. The Technical Lead accepted headless evaluation seal `b9a2e1eec3f96da06f54cabf9d0490e57a558774e61d24388d3438fa5b189e5d`.

| Metric | Accepted headless quality | Failed stationary preview |
| --- | ---: | ---: |
| GPU frame completions | 600/600 | 600/600 |
| Steady completed FPS | 30.022362 | 30.021345 |
| Active IMU intervals ≥10 ms | 0 | 0 |
| Maximum active IMU interval | 6.161259 ms | 8.120557 ms |
| Peak sampled temperature | 39.9 °C | 41.8 °C |
| Preview pipe submissions | None | 104/600 (496 dropped) |

Accepted headless image motion fell from 0.72568917645 to 0.16076895430°/frame RMS, a 77.846031% reduction. The independently reported tracking method yielded about 78.35%. The native effective offset is −3,000,000 ns. Mount, Phase 3A axis, lookahead 15, strength 0.85, crop 1.15, gyro continuity and camera signature remain fixed.

The failed preview log is empty and its pipe reported no error. Pair retention was 600/600 with a queue peak of one. The operator saw both labels on HDMI but had no moving scene with which to assess temporal smoothness. The operator reported FFplay 7.1.6 and a connected HDMI-A-2 output. Preserve the failed run and all headless evidence.

## Controlled reproduction

The old nonblocking sender attempted to finish its pending frame during new frame submissions. When a write filled the pipe and returned EAGAIN, draining space in the pipe did not schedule a writer. A 960×270 BGRA frame contains 1,036,800 bytes. Even an independent fast reader could leave a sequence of later submissions occupied by the same partial frame. The old shutdown loop could expose a short tail at EOF.

A Linux x86_64 host benchmark sent 90 frames per case at a target 30 Hz, with a controlled Linux pipe reader and no FFplay. The bursty reader paused 2 ms each 256 KiB; the slow reader paused 10 ms each 64 KiB. The reader checked ordered frame markers, payload boundaries and total bytes. Max observed producer call time in the revised six runs was 1.446 ms.

| Pipe capacity | Reader | Legacy complete / 90 | Async complete / 90 | Legacy / async trailing bytes |
| --- | --- | ---: | ---: | ---: |
| 4 KiB | Fast | 0 | 90 | 569,344 / 0 |
| 4 KiB | Bursty | 0 | 90 | 569,344 / 0 |
| 4 KiB | Slow | 0 | 20 | 569,344 / 0 |
| 256 KiB | Fast | 37 | 90 | 0 / 0 |
| 256 KiB | Bursty | 27 | 90 | 0 / 0 |
| 256 KiB | Slow | 19 | 21 | 0 / 0 |

The results demonstrate a sender bottleneck independent of display, decoder and GPU. The deliberately slow reader also establishes a real downstream throughput limit, reflected in bounded whole-frame drops. The probe does not determine the Pi FFplay consumption rate or display cadence.

A separate 600-frame host control used a 4 KiB pipe with the fast reader and ran at 30.002 offered FPS. It delivered all 600 complete frames, exactly 622,080,000 bytes and zero fragments or drops. The largest producer submit took 0.951 ms in that run. Host smoke passed 89 unit tests, 31 integration tests and SystemC. All four native CTests passed. Regenerated Phase 3A offline and B03 host CPU/EGL replays passed with 600 frames, zero CPU quaternion/warp coefficient deltas, 100% host GPU mask agreement and unchanged host image-rotation reduction of 43.278712% on that older Phase 3A clip.

```bash
PYTHONPATH=src python3 archive/preview-pipe/benchmark_preview_pipe.py --frames 90 --pipe-bytes 4096
PYTHONPATH=src python3 archive/preview-pipe/benchmark_preview_pipe.py --frames 90 --pipe-bytes 262144
```

The FFplay invocation remains the same for the first Pi A/B comparison: SDL KMSDRM, fullscreen, no audio, raw BGRA at 960×270 with declared 30 Hz demux cadence, and the existing `setpts=0`. A host `showinfo` check returned PTS 0 for each of three distinct frames using that filter. The filter collapses the timestamp sequence; the rawvideo 30 Hz input argument does not restore presentation timestamps after the filter. Treat temporal smoothness as a separate hardware result. If complete pipe delivery passes but physical presentation remains uneven, review an explicit PTS-only follow-up as a separate experiment. [FFmpeg setpts documentation](https://ffmpeg.org/ffmpeg-filters.html#setpts_002c-asetpts) · [FFmpeg rawvideo documentation](https://ffmpeg.org/ffmpeg-formats.html#rawvideo)

## Preview writer and sealed metrics

The producer makes an immutable BGRA composite of matched camera and GPU source IDs and enqueues it without waiting for pipe capacity. The writer owns the current frame and byte offset. It retries on writable events, including between camera arrivals. At most two complete frames wait, plus one in flight (3,110,400 bytes of queued/in-flight payload at 960×270, excluding the producer composite and transient copy). When the queue is full it drops the incoming whole frame. The paired I420 conversion, camera, IMU and GPU can continue when the preview reader fails or slows. Preview outcomes remain part of HDMI acceptance.

On clean closing, allow up to one second to drain. Cancellation discards unsent frames and attempts to finish the active partial frame in that same bound. An unrecoverable reader disconnect or a deadline in mid-frame records failed bytes and stops this stream. The FFplay wrapper terminates a still-running failed reader before closing stdin, so a partial frame is never followed by bytes from a different frame or represented as a clean frame. A permanently stalled or disconnected reader cannot be made to consume its remaining bytes. Successful draining reconciles every frame and byte with no trailing fragment.

`paired-output.json` reports offered, accepted, fully written, whole rejected/discarded and failed frames, partial writes, short writes, EAGAIN, bytes written, final partial failed bytes, queue peak, cancellation, writer/reader status, mean/max queue wait, writer span, and camera sensor timestamp to full pipe write. The resulting equalities are `offered = accepted + rejected_before_enqueue`, `accepted = fully_written + discarded_after_enqueue + failed_frames` and `bytes_written = fully_written × frame_bytes + partial_failed_bytes`. Full acceptance requires zero failed frames or partial failed bytes. Sensor-to-GPU and tail latency stay in `metrics.json`; the separate sensor-to-pipe age in `paired-output.json` measures software transport. HDMI presentation and display latency are unset without separate observation. A physical latency measurement needs a synchronized external observation of a known scene change and the corresponding monitor change.

## Preview-only release and deployment

The previous `native_live` revision check still applies to the normal stage chain. The explicitly approved continuation is confined to `preview-stationary`, `demo` and `evaluate-demo`. It verifies the pinned old headless evaluation and all six source stages recursively. `preview-review` compares the protected deployed source/config/native file hashes against the accepted Git tree and records the actual allowed preview runtime file changes, old and new revisions, accepted evaluate digest and raw qualification seal. The approval digest is SHA-256 of the canonical review body printed by the command, excluding its own `preview_scope_sha256` field. The Technical Lead reviews the release diff and that digest. Moving and stationary continuation stages still check the respective approved predecessor digest and require local READY. Failed preview evidence is never a predecessor. The new HDMI stages and analyses use fresh subdirectories in one new suite.

From the host checkout, use the exact preview release revision. No native build is needed for the experiment. The previously screened ARM64 libraries are reused.

```bash
cd '/home/duyenhung/Desktop/Embedding System/TermProject'
rev=$(git log -1 --format=%H -- src/embedded_video_stabilizer/ui/preview_pipe.py)
./scripts/deploy_pi_day3.sh pi@raspberrypi.local "$rev" --native
```

Open the new deployment printed by the script on the Pi, and set the variables below. Follow the existing power, mount, fan-off, 540p30, 200 Hz and orientation configuration.

```bash
export PYTHONPATH=src EGL_PLATFORM=surfaceless EVS_I420_BACKEND=libyuv
work=/home/pi/project16-day3/run.fPaAxe3G/outputs/day3-20261215T143854Z
old=/home/pi/project16-day3/run.rT2PFvhW
confirmed="$old/outputs/b04-fix-20261216T104611Z"
timing=/home/pi/project16-day3/run.4YLvEb1H/outputs/native-timing-20261216T113648Z
headless=/home/pi/project16-day3/run.PhWvQGQO/outputs/native-gpu-20261216T121501Z
suite="outputs/hdmi-preview-$(date -u +%Y%m%dT%H%M%SZ)"
imu_lib="$old/build/day3b/libevs_imu.so"
gpu_lib="$old/build/day3b/libevs_gpu.so"
common=(--workset "$work" --confirmed "$confirmed" --timing "$timing" --suite "$suite" --accepted-headless "$headless")
libs=(--library "$gpu_lib" --imu-library "$imu_lib")
accepted_eval=b9a2e1eec3f96da06f54cabf9d0490e57a558774e61d24388d3438fa5b189e5d
printf '%s  %s\n' \
  '8e0e7e33dc22b1d49d6a547ce1fdf3a7de2ca971c93e86a2b0b1a25c8d459c8c' "$imu_lib" \
  'f5cd2ad38a9dabb4d5bebae52f7e363cc30cb119cf3455f16e9d52c723a0152b' "$gpu_lib" \
  "$accepted_eval" "$headless/evaluate/SHA256SUMS" | sha256sum --strict -c -
python3 -m embedded_video_stabilizer.native_live preview-review "${common[@]}"
```

Review all three checksum results and the preview review JSON. Record `suite` and the explicitly approved scope digest. On the host, the same read-only review command works with the corresponding local Pi workset and headless evidence directories.

### Optional standalone pipe and screen check

Run only if the Technical Lead requests a transport check before coupling it to the full workload. This shows a moving 150-frame synthetic two-panel pattern with no camera, IMU or roll warp. Confirm both panels appear and describe the marker motion. The software gate is ≥135 full writes with exact accounting.

```bash
python3 -u -m embedded_video_stabilizer.ui.preview_probe "outputs/hdmi-probe-$(date -u +%Y%m%dT%H%M%SZ)"
```

### First operator experiment: 600-frame stationary HDMI

After the Technical Lead approves the scope and previous headless PASS, enter the approved scope digest. Keep the rig stationary during bias and all 600 frames. Enter READY in the Pi terminal, check both panels appear, and record the operator's display verdict separately in the handoff.

```bash
read -r approved_scope
python3 -u -m embedded_video_stabilizer.native_live preview-stationary "${common[@]}" "${libs[@]}" \
  --approve-preview-scope "$approved_scope" --approve-sha256 "$accepted_eval"
```

Require 600 GPU completions and ≥29.7 steady completed FPS, ≥540 fully written preview frames, all 600 preview offers and exact frame and byte reconciliation with zero terminal partial frame and zero transport failures. Require zero stabilization invalid/drop/bypass, zero active IMU gaps ≥10 ms, the accepted gyro/camera profile, ≤5% per-frame invalid area, existing bias/thermal/power gates and separate operator confirmation. Review `$suite/preview-stationary/paired-output.json`, `metrics.json`, `preview.log`, `outcome.json`, and `SHA256SUMS`. A visible image alone leaves the transport and phase gates unchanged.

### Moving HDMI and independent workload evaluation

After the Technical Lead reviews the new stationary evidence and operator confirmation, enter that reviewed stationary manifest digest. Follow the 4 seconds stationary, 12 seconds variable roll and 4 seconds stationary terminal cues from the existing demo. Describe movement smoothness and both panels' visual behavior separately from the measured full pipe writes.

```bash
sha256sum "$suite/preview-stationary/SHA256SUMS"
read -r approved_stationary
python3 -u -m embedded_video_stabilizer.native_live demo "${common[@]}" "${libs[@]}" \
  --approve-preview-scope "$approved_scope" --approve-sha256 "$approved_stationary"
python3 -m embedded_video_stabilizer.native_live evaluate-demo "${common[@]}" \
  --approve-preview-scope "$approved_scope"
```

Demo requires the same absolute processing and transport gates, a verified stationary predecessor and valid roll excitation. The offline stage applies the existing visual and frozen-offset checks to the actual HDMI-workload take and its paired recorded GPU output. The videos are encoded sequentially after live capture, as in the accepted headless protocol. Keep original and fresh evidence private and verify seals from each output directory. Stop on FAIL, BLOCKED, health stop, unexpected losses, wrong display contents, mount or profile changes. Seek Technical Lead review before another physical run.

SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED
