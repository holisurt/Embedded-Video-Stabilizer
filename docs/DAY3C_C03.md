# Phase 3C C03 three-axis offline CPU reference

**SYNTHETIC PASS.** Measured replay remains blocked pending a C02 calibration accepted through independent holdout. Retry A had adequate acquisition, tracking and excitation, with 0.932° RMS, 1.909° P95 and a 54 ms sensitivity interval reaching +40 ms. [C02 retry evidence](../reports/handoff/D3C-C02-TILTED15-RETRY-A-DIAGNOSIS.md)

## Geometry and source contract

C03 reuses the existing signed clock alignment, quaternion integrator, orientation smoother and CPU perspective warp. `t_camera = t_imu + offset` shifts the timestamp of each IMU observation before interpolation. Rates are corrected by the take's bias and rotated into the camera frame by `R_CI`. Negative body-rate increments left-multiply the world-to-camera pose. C03 rejects missing or unordered samples, gaps at or above 10 ms, and extrapolation. Original camera timestamps select poses and CFR timestamps maintain video lineage.

The input OpenCV K/D is rectified once per frame to the same K. The CPU builds the forward rectified rotation transform `K @ R_smoothed @ R_measured.T @ inv(K)` and uses the existing inverse bilinear warp. An input support mask is carried through both resampling stages. The reference uses 15 frames of lookahead, full smoothing strength and 1.12× center zoom. These are offline reference choices. The centered and cropped raw view and the stabilized view use the same resolution, lens correction and zoom. The comparison applies one mask to both views, obtained by intersecting valid output pixels in both views across the full clip.

The `measured` command accepts a sealed C02 capture and the pinned C01 validation. It separately requires a verified C02 `validate` bundle with PASS and an `extrinsics.json` with matching C01, source, threshold, axes and clock records. The capture must match the calibrated camera and exposure profile and native gyro binary. C02 FAIL, fit-only and diagnostic bundles are rejected before decoding. The measured command has no direct matrix or time-offset override. The synthetic command requires synthetic provenance and synthetic clocks.

## Reproduce the reference video

Run from the repository root with the existing NumPy and OpenCV host environment. Choose a fresh directory.

```bash
run="outputs/c03-xyz-synthetic-$(date -u +%Y%m%dT%H%M%SZ)"
PYTHONPATH=src:. python3 -m scripts.day3c_cpu demo "$run"
(cd "$run" && sha256sum --strict -c SHA256SUMS)
cat "$run/result/metrics.json"
```

The default fixture is 150 frames at 960×540/30 FPS, 200 Hz gyro, seed 16, with nonzero D, a nonidentity `R_CI`, a gyro bias and +7.250 ms injected timing offset. Use `--offset-us -12250` for the negative profile and `--scenario stationary`, `x`, `y`, `z` or `xyz` to select motion. Both angular and pixel metrics refer to the neutral view. Angular RMS uses the rotation-vector components X (pitch), Y (yaw), Z (roll). The stabilized orientation is derived from the actual correction applied to the ground-truth camera rotation. Pixel RMS uses nine matched landmarks per frame in the two decoded videos, inside the same common mask. The independent fixture renders the ordered matrix product `Rz(z) @ Ry(y) @ Rx(x)` and computes the analytic body rate from its derivative.

| Metric | Raw reference | Stabilized |
| --- | ---: | ---: |
| Camera X angular RMS | 2.263° | 0.284° |
| Camera Y angular RMS | 2.616° | 0.188° |
| Camera Z angular RMS | 2.757° | 0.219° |
| Landmark position RMS | 59.80 px | 5.75 px |

Maximum pose estimation error against truth was 0.0216°. The 1.12× zoom excludes 20.28% of nominal uncropped area in the shared reference. After zoom, the stabilized view had a 2.45% mean and 6.54% worst-frame invalid area. The full-clip common support covers 80.89% of the output area and is used in both comparison panels. These percentages describe distinct stages.

`outputs/c03-xyz-synthetic-20261218/fixture/raw.mp4` is the original synthetic clip. `result/raw-reference.mp4` and `result/stabilized.mp4` are the two processed views. `result/comparison.mp4`, `result/common-valid-mask.png`, `result/orientations.csv` and `result/metrics.json` carry the comparison and measurements. The top-level manifest seals the inputs and outputs. [Verification and limitations](../reports/handoff/D3C-C03.md)
