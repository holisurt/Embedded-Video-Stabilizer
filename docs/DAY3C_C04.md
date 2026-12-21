# Offline CPU/GLES warp parity (C04)

## Acceptance criteria declared before evaluating C04

Use the C03 CPU result as the reference on a sealed synthetic input. Both paths receive the same CPU-rectified frame and forward homography, with the C03 15-frame symmetric smoothing window and 1.12× centered zoom. The CPU uses OpenCV inverse bilinear sampling. The native GLES shader uses high-precision inverse projection, pixel centers and `GL_LINEAR`. Pose and lens rectification stay on the CPU. A warped upstream support mask uses the C03 CPU support rule on both paths. Native geometric validity comes independently from the shader alpha and is also compared before intersecting it with that support.

Each frame must pass all limits below. Accumulate absolute errors over BGR channels in the intersection of valid pixels. Evaluate both geometric and final masks over the entire output image. Compare all nine landmark centers in that frame's common valid area.

| Metric | Limit |
| --- | ---: |
| Color MAE | ≤0.75 digital levels (8-bit) |
| Color P95 / P99 | ≤3 / 4 digital levels |
| Color maximum | ≤12 digital levels |
| Geometric mask mismatch and final mask mismatch | Each ≤0.01% of all output pixels |
| Maximum landmark displacement between CPU and GPU | ≤0.35 px |
| Invalid output pixels | Black in both paths |

The MAE, P99, maximum, mask and marker limits reuse the existing Day 2 geometry test tolerance. OpenCV uses a 1/32-pixel interpolation table, while GLES samples fractional coordinates directly. The per-axis coordinate rounding can change a full-contrast bilinear interpolation by about four digital levels per axis before output rounding. A 12-level maximum accommodates this worst-case arithmetic and texture precision. The added P95 limit keeps differences that are frequent inside the P99 tolerance visible. These are numerical acceptance limits, separate from calibration and deployment.

An asymmetric identity image and a signed integer translation must match exact pixels and validity. A half-pixel translation over an affine color ramp must match the analytic interior to within one digital level. Fault-injection checks must flag a row flip, an inverse-direction warp and a half-pixel coordinate shift. Synthetic frame counts and timestamps must match the sealed fixtures, including all 150 frames of the reference XYZ sequence.
