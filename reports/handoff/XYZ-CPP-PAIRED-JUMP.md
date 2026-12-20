# Investigate the paired XYZ live jumps

## Disposition

The recorded image jumps are reproducible in the only local candidate matching a 900-frame, 1920×540 live receiver stream and all the supplied landmarks. Root-cause attribution to the actual sender remains BLOCKED pending its bundle. The runtime, profile and both layout paths remain at `78e41d4a1cb32e8ac57b4641995d8e77e5d2833a`. This investigation adds host diagnostic tooling and a controlled fixture.

## Receiver evidence

The file is `/home/duyenhung/Project16-xyz-cpp/live.CYqmxf/receiver/received.ts`. Its SHA-256 is `9d309868186520a04fdabbe18bd2c738938fbe674b4fceed4a99687e30da81d5`. The other two local receiver runs are 960×540 and 1920×540 with 7.733 s duration, respectively. The sender checksum for `live.ChmZzu` still needs to be independently retrieved and compared. The prior operator verification is recorded in the task.

FFprobe and strict FFmpeg decode returned 900 H.264 frames. Zero-based decoder indices, RAW IDs and STABILIZED IDs all run 0–899. PTS is on a 1/90000 time base, with a constant step of 3000 ticks. The five transitions are therefore consecutive coded pictures. The pixels themselves move at those transitions. This observation distinguishes the jumps from a cadence-only issue and leaves additional presentation jitter unmeasured.

For each window, the diagnostic extracts 15 frames on each side of the two adjacent event frames. It fits the same 9×6 checkerboard's inner corners and estimates the relative correction rotation using the sealed C01 K and the shared 1.24× crop. The angle measurement uses the first inner row. The center is the mean of the inner corners. These conventions explain small differences from the operator's board-outline measurement. The pure-rotation fit residual on the ten endpoint frames was 0.04–0.08 px RMS. All 136 distinct window frames were tracked.

| Decoded step → RAW / STABILIZED source IDs | PTS step in ticks | RAW / STABILIZED image step | Image-estimated correction step | Sender event |
| --- | --- | --- | ---: | --- |
| 172→173 → 172→173 in both | 516000→519000 | Edge 0.67° / 6.94° | 6.58° | BLOCKED. The applied warp moves sharply toward the RAW orientation. |
| 202→203 → 202→203 in both | 606000→609000 | Edge 1.41° / 4.18° | 3.51° | BLOCKED. Estimated correction leaves near identity. |
| 351→352 → 351→352 in both | 1053000→1056000 | Edge 0.51° / 5.66° | 5.34° | BLOCKED. The applied warp moves sharply toward the RAW orientation. |
| 653→654 → 653→654 in both | 1959000→1962000 | Center 17.13 / 94.15 px | 2.78° | BLOCKED. The applied warp changes direction. |
| 663→664 → 663→664 in both | 1989000→1992000 | Center 31.81 / 153.94 px | 4.47° | BLOCKED. The applied warp moves away from near identity. |

At 172→173 the estimated correction magnitude is 7.83°→1.27°. At 663→664 it is 0.52°→4.96°. The candidate video carries neither the camera's original CLOCK_BOOTTIME timestamps nor the IMU timeline, frame phases, exact homographies, or render/encoder timing. A curve close to identity can be produced by ordinary smoothing as well as by clipped windows, so the image fit cannot identify a segment cut or a fallback decision.

## Controlled mechanism and regression

A host replay fixture generated a labeled 180-frame synthetic video and constant camera-Z gyro motion of 0.25 rad/s at 200 Hz. Two replay arms used the same images, profile and camera timestamps. The perturbation replaced one pair of 5 ms intervals with a 10 ms interval between source frames 89 and 90. The remaining input IMU IDs were consecutive. Both camera timestamps retained valid pose support. The ordinary arm kept the `stream→stream` phases and measured 0.00° correction step. The injected-gap arm emitted `segment→stream` and measured 7.16°. Both arms decoded 180/180 with matching paired IDs. The baseline pose code restarts integration at the new supported segment and drains the old smoothing window. The two independently clipped averages can thus yield a jump even when consecutive camera frames remain valid. This confirms a mechanism on controlled input. The cause in `live.ChmZzu` awaits its sender evidence.

The fresh host CMake build and 6/6 CTests passed. Sealed moving-capture replay in the single-panel layout decoded 840/840 with the same frame IDs, pose, warp and decoded pixels as the installed host baseline. The diagnostic's exact SHA and CSV joins were also exercised against the unrelated, previously verified `paired-fix/after-paired` sender/receiver evidence. Pi smoke on the current investigation is BLOCKED. Laptop Ethernet `eno1` reported NO-CARRIER. SSH to `10.42.0.2` and the confirmed Pi hostname over Wi-Fi timed out or returned a routing failure. Hardware configuration and deployment were left in place.

## Reproduction and remaining data

Evidence and test output are under `/home/duyenhung/Project16-xyz-cpp/live-ChmZzu-investigation`. `receiver-analysis/` contains PTS, both IDs, checkerboard data, PNG pairs and the five CSV windows. `gap-reproduction.json` holds the controlled result. `fixture-control/` and `fixture-gap/` contain both replays and decisions.

On reconnection, copy the complete sender bundle read-only to a fresh local path. The exact required records are `sent.ts`, `camera.csv`, `imu.csv`, `frames.csv`, `bias.json`, `profile.json`, `settings.txt`, `metrics.json` and the FFmpeg logs. Read the running deployment's `source-revision.txt` and executable hash for provenance. The diagnostic requires exact sender/receiver TS hashes in sender mode, verifies encoder output index against visible IDs and extracts the associated camera timestamp, mapped IMU samples and discontinuities, logged correction, quaternion steps and render timing. Pose-step magnitudes spanning a reset also reflect the change in orientation reference. The runtime ledgers already include these fields. Walk the preceding and following windows before changing the pose stream.

```bash
cd "$HOME/Desktop/Embedding System/TermProject-xyz-cpp"
art="$HOME/Project16-xyz-cpp/live-ChmZzu-investigation"
run=$(mktemp -d "$art/sender-join.XXXXXX")
scp -o StrictHostKeyChecking=yes -r   pi@10.42.0.2:/home/pi/project16-xyz-cpp-paired/live.ChmZzu/sender "$run/sender"
PYTHONPATH=src:. PYTHONDONTWRITEBYTECODE=1 python3 tests/xyz/inspect_jump.py   "$HOME/Project16-xyz-cpp/live.CYqmxf/receiver/received.ts" --sender "$run/sender"   --intrinsics "$HOME/Project16-xyz-cpp/c01/intrinsics.json" --profile "$run/sender/profile.json"   --after 173 203 352 654 664 --out "$run/analysis"
```

The old debug bundle may have only the encoded paired video and sensor/pose logs. Exact image re-rendering needs original full, uncropped pre-warp camera frames. The paired RAW output is cropped and H.264 encoded, which limits its use to image-level verification. If the original camera frames are unavailable, compare a proposed correction using the actual IMU and camera ledgers at each frame ID first, then reproduce the image effect on a separate motion fixture. Use the [existing Ethernet runbook](../../docs/XYZ_CPP_RUNTIME.md#live-receiver-and-sender) for another paired run and preserve its sender and receiver bundles.
