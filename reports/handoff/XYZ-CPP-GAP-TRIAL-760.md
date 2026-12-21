# Gap-trial investigation at source frames 760–774

## Source identification

The laptop file `~/Project16-xyz-cpp/live.gap-trial.xWsIS6/receiver/received.ts` and the Pi file `/home/pi/project16-xyz-cpp-gap-trial.j5V0wM/live.XK2Y9X/sender/sent.ts` both hash to `44277debc85f968a5a04beb54a01dfbd0a95d71fe265d64d085c1296567b0fdf`. The Pi executable hashes to `fb0cb99bd5508d7cfb8140ce53ac854f83edb013117c300d95c00a799debac51`. Its source marker names `782cccde8cca5876d4d8c24ef8c2b1b74a06dddd` plus the gap-trial native diff, SHA-256 `e95715f1b2d353949d95d4edf6d0754b24e634ccf10023c152f3b061dd9914d7`. The local native diff matches that hash. The original worktree diff was captured before investigation as `prior-worktree.diff` in the evidence directory.

The TS strictly decodes to 900 H.264 frames at 1920×540 and 30 FPS. Zero-based decode index, output index, and both visible panel IDs are equal from 0 to 899. Camera sequence equals source ID + 6. PTS advances by 3000 ticks at a 1/90000 s time base. Sender metrics, the frame ledger and FFmpeg progress account for 900 captured, stabilized and submitted frames, zero invalid or bypassed poses, zero drops and zero duplicates. The render FIFO peaked at 15/33 in the complete moving run.

## Event attribution

The full diagnostic window includes 45 frames, IDs 745–789, and checkerboard detections in both panels for all 45. CSV windows include all camera timestamps, interpolation brackets, measured and smoothed quaternions, homographies, and the render and encoder pipe timestamps. Camera and IMU mapped times below are Pi CLOCK_BOOTTIME.

| Source ID and clip time | PTS ticks | Camera sensor time (ns) | IMU support IDs before → after | Min–max IMU intervals across the brackets | Gap and smoother |
| --- | --- | --- | --- | --- | --- |
| 760→761, 25.367 s | 2280000→2283000 | 4158734271000→4158767596000 | 5496/5497 → 5502/5503 | 4.034–5.537 ms | Segment 13 throughout, strength 1 |
| 770→771, 25.700 s | 2310000→2313000 | 4159067543000→4159100864000 | 5562/5563 → 5569/5570 | 3.945–6.034 ms | Segment 13 throughout, strength 1 |
| 773→774, 25.800 s | 2319000→2322000 | 4159167516000→4159200842000 | 5582/5583 → 5589/5590 | 4.209–5.383 ms | Segment 13 throughout, strength 1 |

Segment 13 contains source IDs 627–815, reconstructed by applying the runtime's segment rules after the bias window. Its boundary observations are 4608→4609 at 10.412 ms and 5866→5867 at 10.819 ms. Adding +18 ms maps these gaps to 4154284207357→4154294619412 ns and 4160583344713→4160594163247 ns. The earlier segment cut is already more than 100 frames behind the first event. The later one follows the last event by 42 frames. For all IDs 745–789, the runtime has 15 frames on either side and the gap taper evaluates to 1. The three event windows end at 775→776, 785→786 and 788→789, respectively. The two taper regions are disjoint. Camera steps at the three events are 33.325, 33.321 and 33.326 ms.

| Source ID | Measured / smoothed pose step | Logged correction step | Observed RAW → STABILIZED board step | Logged warp applied to cropped RAW corners | Render queue wait before → after | Encoder submit step |
| --- | --- | --- | --- | --- | --- | --- |
| 760→761 | 2.212° / 0.040° | 2.189° | 4.10 → 47.03 px | 47.04 px | 0.091→0.058 ms | 44.920 ms |
| 770→771 | 2.069° / 0.069° | 2.010° | 8.75 → 55.01 px | 55.01 px | 0.050→0.147 ms | 34.171 ms |
| 773→774 | 1.710° / 0.027° | 1.709° | 4.95 → 47.03 px | 47.01 px | 0.058→0.099 ms | 32.016 ms |

The render FIFO depth is one at all six endpoints. Encoder pipe writes are 2.721→2.337, 2.719→4.248 and 2.582→2.604 ms. Encoder progress is aggregate and display timing is unavailable. The first event has a longer wall-clock submission step and could include playback jitter. All three jumps occur in decoded pixels with constant PTS. The image-derived steps of the relative correction rotation are 2.181°, 2.011° and 1.709°. Applying the logged homography to the already cropped RAW corners reproduces the visible STABILIZED displacements. This is a corner projection on decoded evidence.

Each event is a full-window rotation correction while the observed board changes direction or slows to turn. In RAW, x travels +85.7 and +56.4 px before 760→761, then −34.4 px on the next step. Around 770→771 it goes −53.4, +7.2 and +65.9 px. Around 773→774 it goes +49.96, −2.64 and −34.18 px. The correction carries nearly all of the measured pose step because the average orientation moves only slightly. Projecting the IMU-relative rotation alone at the preceding RAW board location predicts motion vectors of (+51.7, +9.6), (−47.4, −18.2) and (+41.0, +22.3) px. The actual RAW vectors are (+3.6, +1.9), (+7.2, −5.0) and (−2.6, +4.2) px. The regular rotation-only correction thus applies a large compensating warp when little net board motion occurs in that frame pair. The adjacent RAW motion and the logged pose rule out treating these pairs as a stationary-rig test.

## Replay and bounds of the conclusion

The exact gap-trial host build consumed the 900 recorded camera timestamps, the active IMU ledger and original bias, with labeled synthetic black raster input. All 900 baseline homographies match the Pi ledger with a maximum coefficient delta of 4.12e-13. Pose decisions, lookahead timestamps, and both output IDs agree. Independent native-rate integration and SLERP in the continuous window reproduce the camera-frame increments in the ledger within 0.00001° RMS. This verifies the frame-time association against the recorded inputs, including the configured +18 ms convention.

As a diagnostic check, a pinhole planar pose fit on the 9×6 RAW corners with crop-adjusted C01 intrinsics has a median 0.133 px reprojection error on its better IPPE solution. Its 44 relative-rotation steps disagree with the logged IMU estimates by 2.479° RMS. Sweeping the same samples from −60 to +60 ms, with no gap interpolation in the evaluated window, reaches a minimum of 2.453° RMS at +24 ms. This small same-window improvement and large residual do not establish a timestamp correction. The image fit is sensitive to rolling shutter, board geometry and the camera model. C02 calibration remains FAIL. The remaining evidence cannot separate physical translation, calibration, readout effects and other sources of the image/IMU disagreement.

The warp causing the image excursion is confirmed for each pair. A code defect or a validated profile correction has not been established. The gap-trial remains deployed, with no runtime or profile changes. Reconsidering the motion model or calibration requires independently validated camera–IMU timing and extrinsics for this rig and capture signature, and uncropped pre-warp frames with stationary background or an independent pose reference to distinguish image translation from camera rotation. The existing logs suffice for this diagnosis. Additional sender telemetry and a new smoke deployment are SKIPPED.

## Validation and reproduction

- Host build and CTest PASS, exit 0, 6/6.
- Pose replay and marked decode PASS, exit 0, 900/900 at 1920×540, both panel IDs equal the recorded source IDs.
- Existing sealed `capture-v2-retry` single-panel replay PASS, exit 0, 840/840 at 960×540 and 30 FPS. Its decoded frame digests, pose quaternions, homographies and lineage exactly match the previous passing gap-trial output.
- The original native diff and all local refs compare byte for byte with their pre-task snapshots.

Evidence is under the ignored `outputs/live.XK2Y9X.uHnzzR` directory. The full-window CSV includes effective taper strength, source and encoder timing. `cluster-motion.png` plots the board's horizontal turns and angle steps, and `rotation-steps.csv` preserves the visual and IMU comparisons. The two diagnostic scripts in the evidence directory use the existing decoded-frame and checkerboard routines.

```bash
evidence="$PWD/outputs/live.XK2Y9X.uHnzzR"
art="$HOME/Project16-xyz-cpp"
video="$art/live.gap-trial.xWsIS6/receiver/received.ts"
sender="$evidence/live.XK2Y9X/sender"
out=$(mktemp -d "$PWD/outputs/live.XK2Y9X-repeat.XXXXXX")
export PYTHONPATH=tests/xyz:src:. PYTHONDONTWRITEBYTECODE=1
python3 tests/xyz/inspect_jump.py "$video" --sender "$sender" \
  --intrinsics "$art/c01/intrinsics.json" --profile "$sender/profile.json" \
  --after 761 771 774 --out "$out/analysis"
```

Use the [existing build and replay commands](../../docs/XYZ_CPP_RUNTIME.md#replay-parity-and-benchmark) with `pose-input.mp4`, the sender's `camera.csv`, `active-imu.csv`, `capture.json` and the sender profile. Use `--layout paired --stamp yes` for ID verification and a fresh output directory.
