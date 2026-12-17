# D3C-C02 continuity investigation

The original Pi fit sealed a FAIL at frame 421. Strict-host-key SSH verified the two capture bundles and the original failed fit in `/home/pi/project16-day3/run.B4V6WouR/outputs/c02-retry-ab-20261217T154045Z/`. All 20 transferred payloads matched the original manifests. The diagnostic replay used the exact two capture seals and the pinned C01 validation input. The code retains the original PnP solver, pose selection, thresholds and fit path. Diagnostic mode additionally inspects B when A stops at the continuity gate.

| Evidence | SHA-256 of SHA256SUMS |
| --- | --- |
| Original estimate A | `d8297e4d16b51257d833e9cfed612b9ed22507a1e4ddd2ff9e8f0e7f634b32b1` |
| Original estimate B | `feeceb9412c944d703fe3d18733a21c932b6a6b3d516fd941e071af0d31d4e7e` |
| Original failed fit | `f7d5922e6f8a60ccdebd82b2e624f899669d0f7a72a879f30567c91f1d857908` |
| Diagnostic replay | `9595046483a3ff494e9612b8c8ca823b314c520a3e4a5d65344858c026f381b6` |

## Observations

- **Estimate A** failed at frame 421, camera BOOTTIME `16331885800000` ns, 14.030625 s into the take, during YAW. Last valid was 416, with the closest detected corner 83.96 px from the right edge. Frame 417 detected 54 corners with 100.14 px right margin. All four positive-depth refined solutions exceeded the 1 px reprojection gate, with RMS 1.093–1.406 px. At one elapsed frame, the reversed-order candidates had jumps of 11.973° and 5.356° against an 8° limit. Even the 5.356° solution failed reprojection. Frames 418–421 had no complete SB detection and no pose candidates. Frame 421 was the fifth consecutive unaccepted pose, exceeding the limit of four. The corner detector recovered 54 corners in frame 422 during montage collection, after fit tracking stopped.
- **Estimate B** independently failed at frame 339, camera BOOTTIME `16371496568000` ns, 11.297820 s into the take, during PITCH. Last valid was 334, with the closest detected corner 111.25 px from the top edge. Frames 335–339 had no complete detection. Frame 340 yielded 54 corners in the montage.
- The original decoded images show the checkerboard inside the frame and directional smearing during both gaps. Exposure was 23.742–24.952 ms across rejected A frames and 20.510–21.568 ms across rejected B frames. The recorded evidence supports motion blur during the failed intervals. The montage and capture ledgers cannot isolate the relative effects of exposure, rolling shutter, display and encoding. A missing SB detection gives zero returned corners and cannot measure individual partial detections or their edge margins.

## Replay and verification

The verified inputs were placed under ignored local `outputs/c02-continuity-source.N51ua9/`. The local C01 copy and output directory were used as follows:

```bash
PYTHONPATH=src python3 -m scripts.day3c_extrinsics fit --diagnose-continuity \
  --c01 /tmp/evs-c02-c01.EKzjqH \
  --estimate-a outputs/c02-continuity-source.N51ua9/estimate-a \
  --estimate-b outputs/c02-continuity-source.N51ua9/estimate-b \
  --output outputs/c02-continuity-replay-20261217-frame421
```

The command returned exit 1 and reproduced the original continuity failure. Both continuity JSON files and original-frame montages are in the replay bundle. Strict manifest verification of the replay matched all eight files. The replay records base revision `c2b8d2a926aaaa60d3b2e1dd58529a7d89b6670c` and a modified working tree. The original Pi bundles were opened read-only. This task stopped at offline diagnosis. No holdout or hardware capture was run.

Targeted C02 unit and integration tests passed with exit 0. A synthetic integration fixture combined a valid detection with rejected pose candidates and subsequent lost detections, generated the sealed montage, and continued to inspect estimate B.

Full host smoke passed with exit 0 via `EVS_NATIVE_LIBRARY="$PWD/build/b04-fix-host/libevs_gpu.so" EGL_PLATFORM=surfaceless ./scripts/smoke_test_host.sh`. It ran 95 unit tests, 36 passing integrations, two opt-in skips and five SystemC events.
