# Phase 3C C02 rotational camera–IMU calibration

**SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED.** C02 calibrates the rigid 0° Prototype V1 at 960×540 and 30 FPS. C03 is the first consumer of an accepted physical C02 result.

## Input and acquisition

C01 is bound to validation manifest SHA-256 `08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f`. The C01 local checkpoint is `3f39238985fd0b874f7748d3ba271b93d9129116`. The Pi validation records temporary deploy revision `d7b9d13a1ae0c6de58f3dfb00b02e2bd7540c49b`. Strict SSH verification reconciled the five validation payloads and reported PASS with holdout RMS 0.2657297 px. The operator reported fit RMS 0.21883 px. The locked camera uses the IMX219 1920×1080 10-bit sensor mode, ScalerCrop (688, 700, 1920, 1080), 960×540 XRGB8888 main stream, stride 3840 and identity transform. The sealed target has 9×6 inner corners and 18.4 mm square pitch.

Collect two separate estimation takes and one new holdout after freezing. Each capture keeps the unstabilized H.264 frames, the frame ID, camera sequence, sensor and callback timestamps, exposure, crop, cue timestamps, raw IMU register counts and uncorrected gyro XYZ in rad/s. The bounded frame and IMU acquisition paths require zero losses. The native MPU6050 reads bus 1/address 0x68 at nominal 200 Hz. A one-second warmup precedes a fresh 200-sample stationary bias in each take. The recorder uses the existing headless hardware encoder, with preview disabled. Preflight produces a single framing PNG for operator inspection. Estimation can run offline from transferred sealed bundles.

## Axes, time and estimator

- Camera axes are right-handed with +X image right, +Y image down and +Z forward. IMU axes are the signed native MPU6050 register X/Y/Z in their right-handed order. The proper rotation `R_CI` maps IMU coordinates into camera coordinates, so `omega_C = R_CI @ omega_I`. The artifact reports the matrix, with determinant +1 and orthonormal rows.
- Both timestamp series use integer CLOCK_BOOTTIME nanoseconds within each take. Camera time is libcamera SensorTimestamp. IMU time is the native host data-ready observation. A positive offset shifts an IMU event later on the camera timeline. In equations `t_camera = t_imu + offset_ns`, so a camera interval queries gyro at both endpoints minus the candidate offset. The effective offset includes the acquisition timing of this camera, sensor and recording workload. Each take has its own epoch and bias. The historical roll-only −3 ms is scored as a reference.
- With fixed C01 K/D, solve each board-to-camera pose `X_C = R_CB X_B + t_CB`. Test both checkerboard orders and the planar IPPE candidates, then refine by iterative PnP. Choose a positive-depth solution using reprojection and continuity from the previous valid pose. A global 180° board frame choice cancels in the adjacent relative rotation `R_CB(t1) @ R_CB(t0).T`. Only adjacent valid frames contribute motion.
- Integrate negative bias-corrected body rates into incrementally composed world-to-IMU rotations on the native sample grid. At fractional sample times integrate the corresponding fraction under linearly interpolated gyro rates. For each candidate offset, form the gyro relative rotation `G = R_IW(t1) @ R_IW(t0).T`. Predict the camera rotation as `R_CI @ G @ R_CI.T`.
- For each offset use an SO(3)-constrained SVD alignment of signed adjacent rotation vectors, then score the geodesic rotation residual. The offset grid uses the same observed pairs for every tested offset. Estimate each take independently and jointly with equal weight per pair. Freeze the joint result only after both takes pass the gates. Holdout uses the frozen R and offset for scoring. It additionally scores an offset diagnostic with R fixed for timing repeatability. Translation and full spatial extrinsics do not enter the artifact.

## Gates fixed before capture

| Gate | Threshold |
| --- | --- |
| Acquisition | 840 verified frames per 28 s take, camera 29.5–30.5 FPS, sequence contiguous, camera gap ≤50 ms, matched C01 signature and no queue drops. Active native gyro 195–205 Hz with strictly increasing timestamps and every gap <10 ms, including support for the offset grid. |
| Stationary bias | Warm up 1 s and use 200 consecutive observations. Per-axis gyro standard deviation ≤0.015 rad/s, mean-rate norm ≤0.35 rad/s, mean acceleration magnitude 0.65–1.35 g and acceleration magnitude standard deviation ≤0.08 g. |
| Pose tracking | 54 corners and positive-depth PnP solution with RMS ≤1 px. Continuity among solutions within 0.15 px of the best reprojection score. Allow up to 8° rotation and 0.15 previous depth translation per elapsed frame. At most four consecutive missing poses. Adjacent valid pairs cover ≥85% of frame intervals. |
| Common support and excitation | Retain ≥95% of accepted adjacent pairs across the full grid and at least 15 pairs. Camera and native IMU each require all three axis RMS rates ≥5°/s and smallest principal RMS ≥3°/s. |
| Offset | Grid −40 to +40 ms in 1 ms steps. The best offset and its sensitivity interval must lie inside the grid. The interval encloses candidates within the larger of 0.001° RMS or 10% of the best RMS above the best score and spans ≤12 ms. Apply to each estimate, the joint fit and the fixed-R holdout diagnostic. |
| Rotation residual | Each estimation take scored with the joint parameters and the independent holdout scored with the frozen parameters require RMS ≤0.25° and P95 ≤0.50° per adjacent pair. |
| Repeatability | Separate estimation takes differ by ≤3° geodesic R and ≤6 ms offset. The fixed-R holdout timing diagnostic must differ from the frozen offset by ≤6 ms. |

Fit and holdout metrics include device timing, exposure range, common support, axis/principal rate RMS, residuals and offset profiles. Camera pose ledgers retain the selected PnP solution and corner order. At validation PASS the sealed `extrinsics.json` carries the frozen solution, capture seals and C01 provenance. Offset and rotation remain specific to the tested mount and acquisition profile. [Deploy and operator cues](../reports/handoff/D3C-C02.md)
