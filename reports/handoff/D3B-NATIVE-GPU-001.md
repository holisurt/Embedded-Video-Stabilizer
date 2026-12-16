# D3B-NATIVE-GPU-001 · Native GPU roll operator protocol

## Approved evidence and remaining gate

The operator's raw H.264 qualification at `66d583455e172a082f88d7b040ac2488eb6d7015` passed. The host verified all seven stage manifests (46 payloads), original camera and IMU lineage, the A→B capture link, both capture and fit identities, deterministic reconstruction of the freeze, and the frozen seal link to the independent holdout. The qualification seal is `8a7b7e4554e48604f97f7ca5190089cda0d36de052aa5a0dd10c0c0b676492f8`.

| Raw timing stage | Operator result |
| --- | --- |
| Estimate A | −3 ms, signed correlation 0.9914035208, 600/600 supported frames |
| Estimate B | −3 ms, signed correlation 0.9700963280, 600/600 supported frames |
| Freeze | −3,000,000 ns |
| Holdout | −4 ms diagnostic peak, score 0.9923072558; frozen score 0.9922279123, 600/600 supported frames, zero active gaps, maximum used interval 6.337888 ms |

The host independently decoded the three transferred movies and reproduced both −3 ms estimate peaks and the −4 ms held-out peak. Host signed scores were 0.9918578142, 0.9699692394 and 0.9915666921. The host held-out score at the frozen offset was 0.9914392157. The same gates passed with small cross-host optical tracking differences. Host outputs are under ignored `outputs/native-live-review/`; all input worksets remain read-only. Accepted formal B04.2 and the 60-second stationary screen remain PASS, and the original failed trial remains evidence.

The raw timing result is scoped to camera plus native IMU with raw hardware H.264 capture. The scoped Native GPU timing program requires the precise approved seal and both previously screened binary hashes. The original `live_roll` CLI still refuses native motion and the production calibration guard still applies. For the new program, review each PASS before the next experiment. A moving stage requires the digest of its explicitly reviewed predecessor and a local `READY`.

## Prepare the operator checkout and Pi

From the host checkout, deploy the committed implementation. Use the new directory printed by deployment as the Pi working directory.

```bash
cd '/home/duyenhung/Desktop/Embedding System/TermProject'
rev=$(git log -1 --format=%H -- src/embedded_video_stabilizer/native_live.py)
./scripts/deploy_pi_day3.sh pi@raspberrypi.local "$rev" --native
```

The operator reuses both accepted ARM64 libraries. No new build is required for any of these experiments. To review the reproducible build independently, use the following command in the new deployment and keep the experiment pointed at the previously screened libraries.

```bash
./scripts/build_pi_day3b.sh --sdk-root "$HOME/project16-day2/run.Ymf5Hb2z/outputs/sdk-download/root"
```

In the new Pi working directory, set the paths and verify the pinned inputs. Changing mounts, sensor mode, camera crop, libraries or timing qualification blocks reuse. Leave the fan off and use the accepted power and headless setup. Reuse the same concrete `suite` for all stages.

```bash
export PYTHONPATH=src EGL_PLATFORM=surfaceless EVS_I420_BACKEND=libyuv
work=/home/pi/project16-day3/run.fPaAxe3G/outputs/day3-20261215T143854Z
old=/home/pi/project16-day3/run.rT2PFvhW
confirmed="$old/outputs/b04-fix-20261216T104611Z"
timing=/home/pi/project16-day3/run.4YLvEb1H/outputs/native-timing-20261216T113648Z
imu_lib="$old/build/day3b/libevs_imu.so"
gpu_lib="$old/build/day3b/libevs_gpu.so"
suite="outputs/native-gpu-$(date -u +%Y%m%dT%H%M%SZ)"
common=(--workset "$work" --confirmed "$confirmed" --timing "$timing" --suite "$suite")
libs=(--imu-library "$imu_lib" --library "$gpu_lib")
printf '%s  %s\n' \
  '8e0e7e33dc22b1d49d6a547ce1fdf3a7de2ca971c93e86a2b0b1a25c8d459c8c' "$imu_lib" \
  'f5cd2ad38a9dabb4d5bebae52f7e363cc30cb119cf3455f16e9d52c723a0152b' "$gpu_lib" \
  '8a7b7e4554e48604f97f7ca5190089cda0d36de052aa5a0dd10c0b676492f8' "$timing/qualification/SHA256SUMS" |
  sha256sum --strict -c -
```

## First experiment and stationary comparator

**D3B-NATIVE-GPU-BASELINE.** After Technical Lead review, run this headless command in the foreground Pi terminal. Enter `READY`. Hold still at `BIAS_STATIONARY` and `START_STATIONARY` through `CAPTURE_FINISHED`. Allow about 2 seconds for bias, 20 seconds for 600 frames, and a short observation tail. The command has no HDMI subprocess or output encoding. Its result is `$suite/baseline`.

```bash
python3 -u -m embedded_video_stabilizer.native_live baseline "${common[@]}" "${libs[@]}"
```

After reviewing the sealed baseline, run one matched stationary control, holding still for the same duration. This enables the bounded output path and keeps both BGRX/BGRA-derived I420 planes during acquisition. It does not encode or save either video in this stationary control. It writes a paired frame ledger and `control-comparison.json`.

```bash
python3 -u -m embedded_video_stabilizer.native_live reference "${common[@]}" "${libs[@]}"
```

Each stationary arm must complete 600/600 GPU frames at ≥29.7 steady completed FPS, with zero invalid/drop/bypass, ≤5% invalid area on each frame, zero active IMU gaps ≥10 ms, reconciled camera/IMU IDs and valid bias. It also requires a fixed crop, 190–210 Hz measured active IMU rate, ≥29.7 measured camera FPS, no FIFO loss, ≤1° applied stationary roll, sampled temperature below 70 °C and zero newly occurring power/throttling flags. Review GPU and output queue peaks and RSS. The reference control must retain 600 exact pairs.

Treat a control difference exceeding 0.3 steady GPU FPS (1% of target), 2 Hz active IMU rate (1% of nominal), 1 ms maximum active IMU interval (one search step) or 10 ms streaming sensor-to-GPU P95 (one continuity boundary) as material. These are reporting thresholds, with all absolute safety and runtime gates still mandatory. Preserve both workloads and apply timing acceptance only to the actual instrumentation profile tested. One matched control pair supplies first-run evidence about overhead.

## Gated moving GPU diagnostic and actual live quality

The moving clips use 4 seconds stationary, 12 seconds of variable-cadence gentle roll about the optical axis, then 4 seconds stationary. Stay still during bias, follow `BEGIN_GENTLE_ROLL` at frame 120 and `STOP_MOTION` at frame 480, and maintain a static textured scene. No new physical calibration or mount adjustment is required.

The following moving commands require the predecessor manifest SHA-256 as explicitly reviewed by the Technical Lead. First print its digest and send the necessary evidence for review, then enter the approved digest when prompted by the shell command. Each moving acquisition also asks for local `READY`. Run these stages individually, in order.

```bash
sha256sum "$suite/reference/SHA256SUMS"
read -r reviewed_reference
python3 -u -m embedded_video_stabilizer.native_live motion "${common[@]}" "${libs[@]}" --approve-sha256 "$reviewed_reference"

# Offline timing verification for the first moving GPU workload
python3 -m embedded_video_stabilizer.native_live verify-motion "${common[@]}"

sha256sum "$suite/verify-motion/SHA256SUMS"
read -r reviewed_motion
python3 -u -m embedded_video_stabilizer.native_live quality "${common[@]}" "${libs[@]}" --approve-sha256 "$reviewed_motion"

# Offline quality measurements of the actual recorded GPU and camera pixels
python3 -m embedded_video_stabilizer.native_live evaluate "${common[@]}"
```

The motion gate uses the approved −3,000,000 ns effective offset and fixed signed Phase 3A axis. It applies the raw qualification's support, axis, optical excitation, peak separation and sensitivity gates under the paired GPU workload. Verify the held-out diagnostic peak is within 5 ms of the frozen value and the exact frozen score is ≥0.75 and within 0.005 of the peak. The diagnostic peak and curve are retained. The correction continues to use −3 ms. For every moving take require the same runtime gates, ≥4°/s measured projected roll peak and ≥0.1° applied GPU correction. Every quality result independently applies the timing gate to its own take.

The visual evaluation uses the recorded RAW source at the same 1.15× center crop and the recorded GPU result from the identical frame ID. A measurable result requires ≥75% of valid common visual pairs, ≥0.08°/frame raw rotation RMS, ≥15% reduction and ≤5% invalid area on every GPU frame. Holdout and quality stages use different physical captures.

## Optional HDMI

After the headless quality review, first check HDMI with a stationary paired clip. Observe the display in person. The same-source RAW camera view and STABILIZED GPU view are composed in one 960×270 frame and labeled before submission to the existing FFplay/SDL KMSDRM path. The RAW panel is uncropped. The offline quality comparison uses an equal crop. The software verifies no FFplay pipe error, complete preview accounting and at least 90% of frames sent through the pipe. Confirm that both panels are visible and capture the operator display verdict separately before approving the motion demo.

```bash
python3 -u -m embedded_video_stabilizer.native_live preview-stationary "${common[@]}" "${libs[@]}"

sha256sum "$suite/preview-stationary/SHA256SUMS"
read -r reviewed_hdmi_stationary
python3 -u -m embedded_video_stabilizer.native_live demo "${common[@]}" "${libs[@]}" --approve-sha256 "$reviewed_hdmi_stationary"

# Offline timing and visual gates for the added-preview workload
python3 -m embedded_video_stabilizer.native_live evaluate-demo "${common[@]}"
```

The optional HDMI stages are separately identified and gated. Successful pipe submission leaves actual display operation and display latency for operator confirmation.

## Output, ownership and failure handling

- The existing camera and native IMU acquisition workers feed the unchanged RollStream and V3D GPU dispatch worker. Lookahead stays at 15, strength at 0.85, zoom at 1.15 and the gap boundary at 10 ms. Frame ingress capacity is 6, pose-stream frame capacity is 24, retained IMU poses 192 and the GPU work FIFO 18. Camera and IMU memory and loss counters retain separate ledgers.
- After a successful GPU warp, the camera buffer is retained by reference and the borrowed GPU output is copied into an 18-entry FIFO. A single output worker converts both to I420 and writes a frame-indexed, pre-touched arena. The paired arena is 933,120,000 bytes (about 890 MiB) for 600 frames. Startup checks at least 512 MiB available beyond the arena. The 18-entry FIFO covers one 15-frame smoothing tail plus three queued pairs of headroom. It retains at most 18 queued pairs, one in flight and one being submitted. Full queue, missing ID or worker failure fails the experiment. No filesystem video writes or hardware encoding occur during live capture.
- Both actual camera and V3D outputs are encoded **after** the timed live window by one hardware encoder instance at a time. This bounds the runtime load and avoids assuming two simultaneous encoder sessions. The post-capture hardware stage writes two MP4s, strict decode results, frame-indexed submit timings, FFmpeg logs/progress and its own thermal log. If any encoder fails, preserve the sealed failure. The alternative is a paired capture protocol with post-capture encoding; simultaneous real-time recording and live encoder latency remain unverified.
- `camera.csv`, `imu.csv`, `decisions.csv`, `accounting.csv`, `paired-frames.csv`, `metrics.json`, `paired-output.json`, `thermal.csv`, `experiment.json`, `outcome.json` and `SHA256SUMS` separate clock domains, tail decisions and losses. Latency summaries distinguish sensor-to-GPU completion in streaming and tail phases, GPU-to-I420 retention, and post-capture encoder pipe time and drain. FFmpeg progress observes aggregate completion. Preview pipe counts establish software submission only.
- Offline procedures write `timing-fit.json`, `offset-curve.csv`, quality `metrics.json`, `raw_same_crop.mp4` and `comparison.mp4` into fresh sealed directories. The independent measurements use cropped decoded raw pixels and the actual decoded stabilized output. The comparison uses the same synchronized pair. Preserve original private footage locally unless transfer is explicitly approved.
- Stop on FAIL, BLOCKED, 70 °C, newly occurring power/throttle flags, dropped/invalid/bypassed frames, codec errors, incorrect display or mount changes. Use Ctrl+C for an active run. Keep all sealed or partial files and seek Technical Lead review. Use fresh directories for approved follow-up; failed inputs cannot advance the staged chain.

Verify each reviewed result using `sha256sum --strict -c SHA256SUMS` from its sealed directory. The scope is an experimental optical roll-only pipeline.

## Host verification and open hardware gates

- PASS. Host smoke ran 78 unit tests, 31 integration tests and the SystemC five-frame simulation. The native build passed all four CTests. The matched host fixture exercised camera and IMU arrivals, worker ownership, GPU readback copying, a full 15-frame tail and original ID and timestamp binding. Fault tests covered queue overflow, cancellation, discontinuities, GPU/encoder/worker failures, and unapproved or mismatched evidence.
- PASS. Phase 3A offline re-render and B03 CPU replay kept 600 frames, with zero pose and warp coefficient error and 43.278712% host visual reduction. Host EGL llvmpipe parity kept 600 frames, 100% mask agreement, maximum frame MAE 0.180431, P99 of 1 and maximum channel error 4. The earlier Pi V3D replay remains its own accepted evidence.
- UNVERIFIED on Pi under this revision. Both stationary control outcomes, material paired tap overhead, motion timing transfer, measured moving-camera quality and throughput, serial hardware encoding of both captured streams, HDMI pipe performance, physical HDMI and end-to-end display latency remain open.

SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED
