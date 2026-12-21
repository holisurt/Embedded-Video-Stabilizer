# Fixed per-panel crop for the native XYZ paired runtime

## Geometry and scope

The paired C++ renderer retains the rectangle `(64, 36, 832, 468)` in each panel's existing 960×540 output coordinate system and maps it back to 960×540. The extra scale is 15/13 around pixel center (479.5, 269.5). With resize's pixel-center convention the backward map is `x_old = 64 + (x_new + 0.5) × 832/960 − 0.5`, with the corresponding vertical map. The profile's +18 ms camera–IMU offset, 1.24× crop and ±15-frame lookahead still define the base framing and pose. The additional crop acts after that framing.

- RAW reuses its fixed, separable sampling tables and Pi NEON blending with the product of the two zooms. STABILIZED left-multiplies the existing forward homography by the extra crop before taking the inverse. CPU/GLES rendering and the validity mask sample the same composed transform.
- The composite stays 1920×540/30 FPS. Labels and visible IDs are stamped onto the final panels after sampling. Output index, source ID and source timestamp remain shared across both panels.
- Fusing the transforms uses one interpolation from the rectified source. A crop and resize of an already interpolated panel applies a second filter and can use edge extension at the rectangle boundary. The intended geometric mapping is the same. Pixel bytes can differ for sharp edges and because of interpolation precision. For STABILIZED single-panel output the renderer uses the original forward homography directly.
- The paired sender records the applied homography in `frames.csv` and the crop rectangle in `settings.txt`. The clip inspector reads this rectangle when supplied with the matching sender. Older bundles still use their original geometry.

The starting branch was `dev/xyz-cpp-runtime` at `782cccde8cca5876d4d8c24ef8c2b1b74a06dddd`. The gap diff matches the deployed source marker and SHA-256 `e95715f1b2d353949d95d4edf6d0754b24e634ccf10023c152f3b061dd9914d7`. The additional crop diff hashes to `65b4497974949d48bcda3b50f0ed47fbdfdec3bdea4c70e218ad8c96480abadc` and is stored with the local trial evidence.

## Replay, masks and regression

Host and Pi built from the existing SDKs and passed CTest 6/6. `xyz_raw_crop_contract` covers the extra transform at the rectangle edges and exact center, exact equality of RAW and identity-stabilization sampling on a synthetic coordinate ramp, and ≤1 intensity level difference from the two-pass reference on that smooth ramp. A temporary source copy with the extra zoom set to 1.0 failed the rectangle check as expected. The existing adjacent-panel overwrite check and gap handling tests also passed.

The sealed `capture-v2-retry` moving capture passed manifest validation. Before and after, each paired replay decoded 840/840 frames at 1920×540 and 30 FPS. Both panel IDs match the sender frame ledger, and labels are readable on the inspected frame 347. All camera lineage, measured pose and smoothed pose fields match. The maximum difference between the applied after homography and the expected composition of the before homography is 1.14e-13 per matrix coefficient. On 33 sampled frames, the P95 decoded landmark deviations from the predicted crop and scale were 0.165 px in RAW and 0.163 px in STABILIZED. The single-panel replay passed 840/840 at 960×540/30 FPS with exact frame lineage, pose, homography and decoded frame hashes against the gap-trial baseline.

| Motion workload on host CPU | Frames with invalid STABILIZED pixels before → after | Invalid pixels at worst source ID before → after |
| --- | ---: | ---: |
| Sealed moving capture and original camera frames | 46/840 → 0/840 | ID 347, 20,524 (3.96%) → 0 |
| `live.XK2Y9X` camera and IMU ledgers with synthetic black input | 152/900 → 43/900 | ID 465, 92,549 (17.85%) → 66,567 (12.84%) |

The counts use the renderer's validity mask before labels and encoding. The live pose replay uses the original camera timestamps, IMU samples and startup bias. The sender had no uncropped video, so the raster is synthetic. The after mask at ID 465 still intersects the full top edge, entering up to 79 px from the nearest image edge versus 105 px before. At ID 761 the invalid area decreased from 9189 to zero pixels. This crop can cover only part of the invalid region in sufficiently strong motion. It does not change the pose trajectory or the previously observed rotation-only correction steps.

## Pi trial

The new deploy is `/home/pi/project16-xyz-cpp-crop-trial.qN3wlr`. Trial executable SHA-256 is `118dabd189393fc15399d48f063dd420789218b69cc85c2b47d2c825731321c4`. The source marker lists the gap-trial base and the crop diff. The original deploy remains `/home/pi/project16-xyz-cpp-gap-trial.j5V0wM`, with executable SHA-256 `fb0cb99bd5508d7cfb8140ce53ac854f83edb013117c300d95c00a799debac51`. The deployed profile matches byte for byte.

Build using the [host and Pi SDK instructions](../../docs/XYZ_CPP_RUNTIME.md#build). The local evidence directory `outputs/XYZ-CPP-PAIRED-CROP.AcFqTJ` includes build logs, mask and geometry scripts, frame ledgers, and the live runner. Use the [Ethernet receiver, FFplay and sender commands](../../docs/XYZ_CPP_RUNTIME.md#live-receiver-and-sender) with the crop-trial deployment for the moving-rig check. The stationary sender bias still requires the operator to hold the rig still until `CAMERA_STARTED`.

| Raspberry Pi 4 stationary Ethernet trial | Geometry at 30 FPS | Captured / sent / decoded | Steady submit FPS | Composition median / P95 (ms) | P95 render wait steady / all (ms) | Render FIFO peak |
| --- | --- | --- | ---: | --- | --- | ---: |
| Gap-trial paired, `ntYwPR` | 1920×540 | 900 / 900 / 900 | 30.018 | 4.822 / 5.013 | 0.093 / 0.103 | 15/33 |
| Crop-trial paired, `JRG4rO` | 1920×540 | 900 / 900 / 900 | 30.004 | 4.781 / 5.034 | 0.095 / 242.461 | 15/33 |
| Crop-trial stabilized, `DqBIAM` | 960×540 | 900 / 900 / 900 | 30.017 | 1.272 / 1.371 | 0.071 / 0.072 | 15/33 |

All sender and receiver commands exited 0. All three runs had exact sender/receiver TS parity, correct source IDs, no invalid or dropped frame decisions, and no queue overflow. Both cropped-trial streams used V3D 4.2.14.0, libyuv, and hardware H.264 on bcm2835-codec `/dev/video11`. Temperature after each run was 26.2–27.7 °C and throttling flags remained 0x0.

For steady statistics, use streaming decisions with at least 470 ms of source lookahead. Compute submit FPS over consecutive steady output indices. P95 submit interval in paired mode is 35.045 ms before and 35.329 ms after. The paired baseline had one active IMU gap and no segment-phase emissions. The paired crop trial had eight active gaps and 108 segment-phase emissions. All waits above 33 ms in that trial were inside segment drains (94 frames) or the tail drain (13 frames). Its steady queue wait and composition times remained close to the fresh baseline. The all-frame P95 includes the different drain loads across these trials. There was no sustained drift in the steady queue and no increase in peak depth. Moving-rig verification on the new deployment remains UNVERIFIED.

An additional paced V3D replay on the Pi used the same sealed moving capture on both executables under `motion.PIMTGV`, with libyuv and bcm2835 hardware H.264. Both decoded 840/840 with matched paired IDs. The GPU mask counts agree with the host counts, from 46 frames with invalid pixels to zero after crop. Steady submission was 30.226→30.192 FPS. Median/P95 composition was 5.009/6.967→5.280/7.414 ms. P95 render wait was 44.817→14.293 ms. These replay timings include the concurrent decoder and admission pacing from the recorded capture. Both replay commands and decode checks exited 0. Throttling remained 0x0.

| Trial | SHA-256 of both sender and receiver TS |
| --- | --- |
| Paired before | `21f71128db266fac8d3c8ca9faa37b30a36bfa60c2f57a0dbf62b0f257300b5c` |
| Paired after | `05a76d613823b453aca0e8f4cf47e1f6bb666165ec30ee57e237e256fe80b28e` |
| Stabilized after | `c599e76c64f5282f9199a4d4958ee52bde1dba93fa0829aa02c00899d2290b5d` |

## Release verification

The release candidate built from a clean Git index export and passed 6/6 host CTests. A read-only inventory of the tested Pi deployment matched all 24 files under `native/` and `configs/xyz-demo.json` byte for byte. The sorted source manifest followed by the profile entry hashes to `73dda660317be3e952bd51856d8689576b754b7cf8a72a0c9acd09eea582b39b`. The Pi CTest, replay and live results above are the recorded results of that matching deployment. The [runtime guide](../../docs/XYZ_CPP_RUNTIME.md#prepare-the-release-inputs) documents the existing C01 asset, dependencies and how to build the tagged source on a fresh Pi.
