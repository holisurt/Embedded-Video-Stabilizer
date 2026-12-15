# D3B-B04.2 timing investigation and operator handoff

**SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED.** B04.1 PASS. B04.2 remains FAIL at `7779c6914b53ac5b5646ac09ee2b9da6df9dcb38` against the zero-invalid-frame gate. B04.3 is BLOCKED pending Technical Lead review of this investigation and a passing controlled B04.2 retry.

## Verified original evidence

The B04 archive and extracted workset matched byte for byte. Both SHA-256 manifests passed for the 20 payloads. All 240 stationary camera observations used the accepted scaler crop. The GPU completed 238 frames at 29.77777 steady FPS, with two invalid frames and zero drops. Peak camera queue was 5/6, with zero IMU queue drops, maximum applied roll 0.00314881°, zero invalid image area on GPU-completed frames, median GPU warp 9.15329 ms, 39.4 °C sampled peak and flags `0x0`. The original archive and both runs were read only. The audit records manifest fingerprints, start/end scopes and gap details without editing original summary files.

| Source | Before camera callback window | Inside | After | Entire CSV | Received by RollStream |
| --- | ---: | ---: | ---: | ---: | ---: |
| B04.1 preflight | 11 | 0 | 1 | 12 | No pose stream |
| B04.2 stationary | 8 | 4 | 1 | 13 | 12 |

The camera-active count requires both IMU observations inside the callback bounds. No gap crosses either bound in these runs. The original RollStream report is scoped to consumer ingestion. The only post-window stationary gap ends at sample 2069, 29.19 ms after the final camera callback. The original run lacks a full dispatch trace to prove which individual observation contributed to the difference between 13 CSV intervals and 12 stream intervals.

| Right sample | Ready interval (ms) | Previous burst wall (ms) | Previous burst end to next ready (ms) | Strict interior sensor frame at −1 ms | GPU calls overlapping the post-read interval |
| --- | ---: | ---: | ---: | --- | --- |
| 826 | 10.998400 | 3.029998 | 7.965291 | None | 37 |
| 875 | 20.537429 | 1.695110 | 18.840838 | 61 | None |
| 900 | 12.994491 | 1.861776 | 11.124918 | None | None |
| 915 | 12.414417 | 1.790036 | 10.617733 | 67 | 64 |

Those GPU overlaps indicate timing coincidence. Frame support is based on the gap aligned to sensor time, so two of the four observation gaps invalidated camera frames. No interpolation crossed a gap.

| Sensor-to-GPU completion | Count | Median (ms) | P95 (ms) | P99 (ms) | Maximum (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Stream | 223 | 543.762 | 545.708 | 556.109 | 558.313 |
| Shutdown tail | 15 | 796.582 | 929.906 | 941.810 | 944.786 |

Tail GPU processing started 436.856 ms after the final camera callback. Original aggregate percentiles include both phases. The original logging cannot attribute that delay among device and writer close, consumer work and GPU submission. The new lifecycle timestamps instrument those boundaries independently. The stream distribution and the 29.77777 completion FPS do not establish steady GPU overload.

## Ranked hypotheses and source audit

1. **Post-burst observation delay is the strongest active-window finding.** The 875 and 900 gaps spend 18.841 and 11.125 ms after ordinary preceding bursts and outside any logged synchronous warp call. `Mpu6050Source` polls I²C register `0x3A` and uses a nominal 0.5 ms `Event.wait()` after a miss. The uninstrumented span mixes register wall time, readiness timing, timed waits, runnable delay, Python resumption and loop work. Run-queue evidence and wait measurements are needed to resolve the cause.
2. **Burst-call and camera startup effects also merit isolation.** The stationary gap at sample 402 precedes camera-active capture. Its 113.166 ms interval includes **112.499 ms** in the prior burst wall measurement. Preflight also had 290.542 ms and 183.477 ms gaps after the accepted bias window and before its first callback, with ordinary prior bursts. This identifies more than one place to investigate. The burst-wall timestamp spans the Python/I²C call and cannot distinguish bus time from driver, wake or interpreter return delays.
3. **Shared interpreter and writer contention are plausible modifiers.** The Picamera2 callback copies the visible image and publishes metadata. The IMU worker decodes a burst, publishes it to its bounded sensor queue and builds a row for the asynchronous CSV writer. Python row conversion, queue operations and cyclic GC can affect scheduling or interpreter availability even with separate hardware ownership. The main consumer pops up to 32 IMU samples before polling its camera queue. GPU calls are synchronous on that consumer only. Queue overflow has no supporting evidence in this run, and sustained GPU blocking does not explain the two non-overlapping gaps.

The strict 10 ms boundary, sensor configuration, calibration, camera profile, threading and pose policy are retained. No scheduling, logging or acquisition mitigation is proposed for release before reviewing the comparison evidence.

## Diagnostic instrumentation

- `imu.csv` keeps the Day 2++ fields and adds count and total requested/wall times for explicit sleeps, and wall time spent reading `schedstat`. Poll and burst intervals include time up to return to Python. The prior CSV time measures the producer's row assembly and batch handoff. `publication_ns` measures publication to the sensor queue. The kernel scheduler delta is the runnable wait counter sampled near successive publications, independent of wall wait excess. Missing counters remain blank, and `kernel_sched_schedstats` records the setting if readable. [Linux schedstat semantics](https://docs.kernel.org/scheduler/sched-stats.html#proc-pid-schedstat)
- `imu-writer.csv` records batch sample IDs and before-enqueue, writer-start and `writerows` completion timestamps. It measures asynchronous queue residence and buffered writer wall time. `imu-dispatch.csv` records burst completion to consumer dequeue at most 4,096 retained samples. `gc.csv` records observed GC events lasting at least 0.5 ms. Correlation with these lanes is not direct causal evidence. The audit's post-read residual is unlabeled host time.
- `metrics.json` retains the previous aggregate `timing` and adds `timing_by_phase`, including counts, maxima and first-tail delay. `lifecycle_boottime_ns` brackets stationary bias completion, camera startup, camera close, IMU plus writer close and tail drain. The IMU-only workload has its own active window. Camera arms use the observed callback window. Steady GPU timing covers completed stream-phase calls. Shutdown tail and total recording scopes remain separate.
- Extra measurements are opt-in for this 8-second workload. Two additional CSVs are bounded by batch count and dispatch capacity, and trace collection adds one scheduler snapshot per observed sample where supported. Compare trace-on and trace-off on each arm before attributing an effect to the workload. A single pair per arm is diagnostic evidence, with run-to-run variation still possible.

## Deploy and build

On the host in the repository root, run the deployment command as the operator using the confirmed endpoint and host key. The revision resolves to the checkpoint introducing `imu_audit.py`.

```bash
./scripts/deploy_pi_day3.sh pi@raspberrypi.local "$(git log -1 --format=%H -- src/embedded_video_stabilizer/imu_audit.py)" --native
```

On the Pi, work from the new path printed as `Deployment directory`. Build with the existing EGL/GLES packages or the retained Day 2++ SDK.

```bash
if pkg-config --exists egl glesv2; then
  ./scripts/build_pi_day3b.sh
else
  ./scripts/build_pi_day3b.sh --sdk-root "$HOME/project16-day2/run.Ymf5Hb2z/outputs/sdk-download/root"
fi
```

## Operator comparison

Keep the tested cardboard mount, cables, camera profile and fan-off state. Hold the rig stationary and use the same power, storage and background workload for all runs. Review the health baseline and let the board reach a similar starting temperature before each pair. Set variables in the fresh deployment. Use new output directories and leave the failed B04.2 recording intact.

```bash
export PYTHONPATH=src EGL_PLATFORM=surfaceless
work=/home/pi/project16-day3/run.fPaAxe3G/outputs/day3-20261215T143854Z
suite="outputs/b04-imu-diagnostic-$(date -u +%Y%m%dT%H%M%SZ)"
runs=(--calibration calibration-retry-20261215T145325Z
      --fit fit-retry-20261215T145325Z
      --evaluation evaluation-retry-20261215T150929Z
      --reference offline-retry-20261215T150929Z
      --library build/day3b/libevs_gpu.so)
python3 -u -m embedded_video_stabilizer.live_roll preflight "$work" "$suite/preflight" "${runs[@]}"
```

The one preflight on this deployment provides the current-revision proof required by the existing B04 guards. After PASS and review, each command below is a separate foreground operator run. Enter `READY` on each, remain still through the bias and capture cues, and allow the shutdown trace to seal. Expect about 2 seconds of bias plus 8 seconds of workload and setup/cleanup. The camera arms request 240 frames at 30 FPS. The IMU-only arm uses an 8-second BOOTTIME window. Camera without GPU runs the same camera ingest, pose support and smoothing, classifying valid GPU-eligible frames as diagnostic bypass.

```bash
diag() {
  local run=$1 mode=$2
  shift 2
  python3 -u -m embedded_video_stabilizer.live_roll stationary "$work" "$suite/$run" \
    "${runs[@]}" --prior "$suite/preflight" --diagnostic "$mode" "$@"
}
diag imu-off imu-only
diag imu-on imu-only --imu-timing
diag camera-on camera-imu --imu-timing
diag camera-off camera-imu
diag gpu-off camera-imu-gpu
diag gpu-on camera-imu-gpu --imu-timing
```

Review each result before the next command. Stop on source/writer failure, current throttling, a newly latched fault, or 70 °C. Preserve any partial evidence. Diagnostic PASS indicates accounted capture for that arm. It does not clear the B04.2 gate. In the GPU arm, `b04_2_gates_failed` shows the reference gates, including zero invalid frames. None of these diagnostic certifications can authorize B04.3. Analyze the sealed matrix locally and keep the output outside the sealed workset.

```bash
python3 -m embedded_video_stabilizer.imu_audit "$suite.summary" \
  "$suite"/{imu-off,imu-on,camera-off,camera-on,gpu-off,gpu-on}
(cd "$suite.summary" && sha256sum -c SHA256SUMS)
```

After Technical Lead review, nominate only the change supported by the measured timing mechanism, or a single controlled confirmation on the same setup if review supports that. Run one fresh **untraced** B04.2 with the unchanged gates. Capture failure stays visible and further motion work waits for review.

```bash
python3 -u -m embedded_video_stabilizer.live_roll stationary "$work" "$suite/b04-2-controlled-retry" \
  "${runs[@]}" --prior "$suite/preflight"
```

## Host verification

Host smoke exercised 55 unit tests, 28 integration tests, three native CTests and SystemC. The new checks cover split latency summaries, exact-threshold scope and offset, detailed poll and sleep fields, producer-to-writer batch timing, all diagnostic arms and unchanged invalid-frame gates. A rerun of the accepted Phase 3A data retained 600/600 exact frames and zero pose and warp deltas. The operator's sealed originals and the original failed recording remain available. No Pi workload was executed during implementation. [Live runner](../../src/embedded_video_stabilizer/live_roll.py) · [MPU6050 timing](../../src/embedded_video_stabilizer/imu/mpu6050.py) · [Offline audit](../../src/embedded_video_stabilizer/imu_audit.py)
