# Phase 3C C01 camera intrinsics

**SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED.** The physical target is the Prototype V1 at the accepted 0° orientation. The 540p30 preview and its 15-frame lookahead, 0.85 strength and 1.15× crop are the downstream baseline. C01 measures the native camera stream before stabilization and cropping. The camera-to-IMU rotation, effective timing offset, gyro bias qualification and downstream rectification are separate work.

## Target preparation

Print a black-and-white checkerboard with **9 columns × 6 rows of inner corners**. Its printed pattern has **10 × 7 squares**. Use a nominal **25 mm pitch**, so the printed pattern is about **250 × 175 mm** before the white margin. A4 landscape fits at actual size. Use at least 10 mm of clear white margin on all sides, with print scaling disabled. Mount the glossy-free print flat on a rigid backing. Use even lighting and avoid reflections, shadows, bends and blur. Measure several pitches horizontally and vertically with a ruler to verify square cells and record the actual pitch in millimetres. Use one board ID and the same physical board for both data sets.

Keep the focus, lens, mount and stream configuration fixed. Keep the complete pattern and white margin inside the frame. For corner shots, bring the *inner corners* near the relevant two edges. Roughly 0.3–0.6 m is a starting distance for a board of this size. Adjust for the visible pattern rather than relying on a fixed distance.

## Coordinate and model contract

- Pixel coordinates use the original 960×540 Picamera2 main stream. Integer pixel centers start at the top-left, +u goes right and +v goes down. Lossless PNGs retain the three BGR color bytes of each XRGB8888/BGRX camera pixel. Capture strips the unused X byte. The tool applies no resize, flip, undistortion or stabilization crop.
- Camera axes are right-handed with +X image right, +Y image down and +Z forward. Checkerboard object points are `[column * square_mm, row * square_mm, 0]` in detector order. The origin is an inner corner that an unmarked board can exchange with its opposite corner under 180° rotation. Per-view OpenCV pose maps the board into the camera as `X_camera = R_board_to_camera @ X_board + t_board_origin_camera`. These poses describe the checkerboard only.
- `K` is the zero-skew pinhole matrix in pixels. `D` is the OpenCV normalized-coordinate Brown–Conrady vector `[k1, k2, p1, p2, k3]`. The model maps ideal rays to distorted input pixels. C01 reports the original distorted-plane K. A rectified K and valid rectification region depend on the later output geometry decision.
- Signature validation pins the Phase 3A sealed fit as camera provenance. It checks 0° identity transform, XRGB8888 960×540 main stream including stride and frame size, 10-bit 1920×1080 sensor stream, requested 30 FPS and `ScalerCrop (688, 700, 1920, 1080)`. Each burst also checks consecutive sequence IDs, monotonic sensor timestamps with intervals ≤50 ms, camera observations on the documented BOOTTIME clock and zero capture-queue drops.
- A PASS applies to the observed image footprint, board flatness and the accepted camera configuration. Treat changes to focus, active crop, stream size, sensor mode or orientation as a new calibration requirement. The experiment does not quantify rolling shutter, optical accuracy beyond sampled regions or uncertainty from board printing/flatness. The output schema is intrinsics-only and does not satisfy the measured production calibration contract.

## Collection and acceptance

Capture 20 selected **fit** views and 8 selected **holdout** views after freezing a passing fit. Each starts with foreground `READY`. Reposition for each cue, hold steady and enter `SHOT`. Each shot takes a bounded 60-frame burst and saves its final frame. The software keeps unsuccessful detection shots as lossless PNGs. A pose allows up to three detection attempts. Capture selects the first complete SB checkerboard detection for each cue before reprojection is evaluated. A failed stage remains sealed. Use a fresh run on retry.

The operator should review the chart, mount, cues and original PNGs. The software applies these gates at the native image dimensions.

| Gate | Fit | Independent holdout |
| --- | --- | --- |
| Required observations | Exactly 20 selected distinct images; all 54 corners per image. | Exactly 8 fresh selected distinct images; frozen fit seal, same board and camera signature, distinct capture session ID. |
| Global and worst-view RMS | ≤0.50 px global, ≤0.80 px worst view. | ≤0.65 px global, ≤1.00 px worst view and ≤1.20 px pooled P95. |
| Image footprint | ≥20 occupied cells of a 6×4 grid of the whole image plus all four extreme corner regions. | ≥14 occupied cells plus all four extreme corner regions. |
| Board-normal diversity | For each of the two camera-axis tilt components, at least two views ≥+15° and two ≤−15°. Smallest inner-corner hull ≤12% of image area and largest ≥20%. | At least one tilt ≥+10° and one ≤−10° for each component. |
| Near duplicates | Exact image duplicates rejected. | Exact image duplicates rejected within and across sets. Minimum RMS corner registration distance ≥12 px from every fit view and between every pair of holdout views. The comparison handles the symmetric 180° corner order. |
| Model | Finite five-coefficient model, each focal length between 0.4 and 2.0 times image width, fx/fy in [0.90, 1.10], and principal point within the central half of both dimensions. | Frozen K/D. Only each board pose is solved. All evaluated board points must be in front of the camera. |

The coverage cells are occupied by observed inner corners. An extreme region requires a corner both in the outer 15% horizontally and the outer 18% vertically at that image corner. Board normals are expressed in camera coordinates with the sign chosen for nonnegative Z. Each signed tilt component is `atan2(n_x or n_y, n_z)` in degrees.

OpenCV fits K/D and per-view poses on the fit set. For each holdout view the solver uses the 27 corners with even row-plus-column parity to estimate its board pose and scores reprojection on the other 27. RMS is the square root of mean squared Euclidean pixel error over scored corners, pooled across views for the global gate. Holdout never updates K/D. Report failed gates as measured. A new fit calls for new holdout images gathered after that fit is sealed.

## Data and review

Each phase writes a fresh directory and SHA-256 manifest. A capture bundle stores all attempted PNGs, per-image sensor timestamp, callback timestamp, exposure, sequence, crop, negotiated configuration and capture disposition. The pinned Phase 3A fit payload and its manifest are copied as read-only provenance evidence into the capture bundle. Offline fit redetects corners from selected images and records the points and image hashes, a sealed `intrinsics-candidate.json` and coverage/pose/reprojection metrics. Holdout records its redetected corners and metrics with both input seals. It publishes `intrinsics.json` when its gates pass, with the frozen K/D and both capture references. Review `outcome.json` before using a candidate and verify the manifests from inside each bundle. [Commands and host verification](../reports/handoff/D3C-C01.md)
