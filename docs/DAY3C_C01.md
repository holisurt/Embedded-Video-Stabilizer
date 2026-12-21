# Camera intrinsics and holdout (C01)

**SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED.** The physical target is the Prototype V1 at the accepted 0° orientation. The 540p30 preview and its 15-frame lookahead, 0.85 strength and 1.15× crop are the downstream baseline. C01 measures the native camera stream before stabilization and cropping. The camera-to-IMU rotation, effective timing offset, gyro bias qualification and downstream rectification are separate work.

## Target preparation

Use a flat checkerboard with **10 × 7 squares** and **9 columns × 6 rows of inner corners**. Keep one board ID, physical target and measured pitch for both data sets.

### iPad Air 5 display target

1. Save the original PNG to Photos. Rotate the iPad to landscape, open the image full-screen and tap to hide the controls. Keep the entire PNG visible at its original aspect ratio, including all four white margins. Avoid pinch zoom, crops, stretching and split-screen. Keep this presentation fixed for fit and holdout. [iPad Air 5 checkerboard PNG](C01_checkerboard_iPad_Air_5_landscape.png)
2. The image is 2360 × 1640 px with 192 × 192 px cells and white margins of 220 px on each side and 148 px at top and bottom. This gives about 18.47 mm per square if the image fills the iPad Air 5 native 264 ppi display. Use the actual on-screen measurement for calibration. [Apple iPad Air 5 specifications](https://support.apple.com/en-us/111887)
3. Measure center-to-center grid pitch with a ruler against the display without pressing the glass. Measure from the first to last inner corner along one row and divide by **8**. Measure from the first to last inner corner along one column and divide by **5**. Record both spans in millimetres. If the two pitch estimates agree within the ruler's measurement precision, use their mean for `--square-mm`. If they disagree, check the aspect ratio and remeasure before capturing.
4. Use a stable brightness and avoid reflected lights, smudges, visible banding and moiré. Inspect the captured Pi PNGs at normal size. Adjust the display angle, lighting or brightness if artifacts obscure corners. Hold the tablet still for each shot. Keep the same image, display scale and measured pitch through both data sets.

### Printed target

For a printed alternative, use the 25 mm A4 landscape board with at least 10 mm of clear white margin. Print at actual size with scaling disabled and mount the matte print flat on rigid backing. Measure both axes using the same span method. [A4 checkerboard PDF](C01_checkerboard_A4_10x7_25mm.pdf)

Keep the focus, lens, mount and stream configuration fixed. Keep the complete pattern and white margin inside the frame. For corner shots, bring the *inner corners* near the relevant two edges. Adjust shooting distance for the visible pattern and the target size.

## Coordinate and model contract

- Pixel coordinates use the original 960×540 Picamera2 main stream. Integer pixel centers start at the top-left, +u goes right and +v goes down. Lossless PNGs retain the three BGR color bytes of each XRGB8888/BGRX camera pixel. Capture strips the unused X byte. The tool applies no resize, flip, undistortion or stabilization crop.
- Camera axes are right-handed with +X image right, +Y image down and +Z forward. Checkerboard object points are `[column * square_mm, row * square_mm, 0]` in detector order. The origin is an inner corner that an unmarked board can exchange with its opposite corner under 180° rotation. Per-view OpenCV pose maps the board into the camera as `X_camera = R_board_to_camera @ X_board + t_board_origin_camera`. These poses describe the checkerboard only.
- `K` is the zero-skew pinhole matrix in pixels. `D` is the OpenCV normalized-coordinate Brown–Conrady vector `[k1, k2, p1, p2, k3]`. The model maps ideal rays to distorted input pixels. C01 reports the original distorted-plane K. A rectified K and valid rectification region depend on the later output geometry decision.
- Signature validation pins the Phase 3A sealed fit as camera provenance. It checks 0° identity transform, XRGB8888 960×540 main stream including stride and frame size, 10-bit 1920×1080 sensor stream, requested 30 FPS and `ScalerCrop (688, 700, 1920, 1080)`. Each burst also checks consecutive sequence IDs, monotonic sensor timestamps with intervals ≤50 ms, camera observations on the documented BOOTTIME clock and zero capture-queue drops.
- A PASS applies to the observed image footprint, target geometry and the accepted camera configuration. Treat changes to focus, active crop, stream size, sensor mode or orientation as a new calibration requirement. The experiment does not quantify rolling shutter, optical accuracy beyond sampled regions or uncertainty from target scale, flatness or display artifacts. The output schema is intrinsics-only and does not satisfy the measured production calibration contract.

## Collection and acceptance

Capture 20 selected **fit** views and 8 selected **holdout** views after freezing a passing fit. Each starts with foreground `READY` and opens one camera stream for the session. Reposition for each cue, hold steady and enter `SHOT`. The tool takes the first 60 consecutive camera frames with sensor timestamps strictly after the SHOT mark on CLOCK_BOOTTIME and saves the last frame. The software keeps unsuccessful detection shots as lossless PNGs. A pose allows up to three detection attempts. Capture selects the first complete SB checkerboard detection for each cue before reprojection is evaluated. A failed stage remains sealed. Use a fresh run on retry.

Either capture role can enable MJPEG with `--preview-port 8765`. On the laptop, open the SSH forward in the handoff and browse to `http://127.0.0.1:8765/` after the Pi prints its listening address. One browser stream at about 10 FPS shows the four image-corner regions, pose number and cue. Overlay and JPEG work use a copy and a single latest-frame slot. Closing or refreshing the page leaves the camera and SHOT collection running. Enable the preview when positioning and keep using the SSH terminal for commands. The legacy `frame_id` remains 59 for the saved frame. New bundles also store the burst index, first and last continuous source IDs, first and last sequence and sensor timestamps, and the SHOT mark.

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

For a sealed PASS fit capture that needs corner coverage, run `supplement-corners` with the original bundle as `--source`. It verifies every source payload against the source manifest before prompting for READY, and uses the source board ID, measured pitch and pinned camera signature. Open the integrated preview and capture poses 05 top left, 06 top right, 07 bottom left and 08 bottom right. Each saved SHOT must detect all 54 inner corners and place at least one in its assigned extreme region using the fit coverage function. After a failed SHOT, reposition and retry within the existing three-attempt limit.

The fresh bundle contains 16 byte-identical retained PNGs, four selected replacements and any rejected new attempts. `source/` keeps the original capture metadata and manifest, and `provenance.json` maps each selected pose to its acquisition session, original filename and SHA-256. The original and replacement capture records are checked independently for BOOTTIME and burst lineage. The regular `fit` command rechecks the bundle, retained image hashes and replacement corner coverage before fitting the 20 views. [Corner supplementation commands](../reports/handoff/D3C-C01-CORNERS.md)

For a holdout capture missing both upper regions, use `supplement-corners --role holdout` with the original sealed PASS acquisition as `--source` and its original `--frozen` fit. The tool checks the source manifest and frozen fit seal before READY. Capture pose 01 top left and pose 02 top right. The new holdout bundle retains poses 03–08 byte-for-byte and records both acquisition sessions and the original frozen fit seal. Run `validate` on all eight poses with that same fit. Validation scores the frozen K/D with the regular C01 gates, including the 12 px minimum registration distance both to fit views and between holdout views. [Holdout supplementation commands](../reports/handoff/D3C-C01-HOLDOUT-CORNERS.md)

Each phase writes a fresh directory and SHA-256 manifest. A capture bundle stores all attempted PNGs, per-image sensor timestamp, callback timestamp, exposure, sequence, crop, negotiated configuration and capture disposition. The pinned Phase 3A fit payload and its manifest are copied as read-only provenance evidence into the capture bundle. Offline fit redetects corners from selected images and records the points and image hashes, a sealed `intrinsics-candidate.json` and coverage/pose/reprojection metrics. Holdout records its redetected corners and metrics with both input seals. It publishes `intrinsics.json` when its gates pass, with the frozen K/D and both capture references. Review `outcome.json` before using a candidate and verify the manifests from inside each bundle. [Commands and host verification](../reports/handoff/D3C-C01.md)

## Verified intrinsics

C01 is bound to validation manifest SHA-256 `08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f`. The C01 local checkpoint is `3f39238985fd0b874f7748d3ba271b93d9129116`. The Pi validation records temporary deploy revision `d7b9d13a1ae0c6de58f3dfb00b02e2bd7540c49b`. Strict SSH verification reconciled the five validation payloads and reported PASS with holdout RMS 0.2657297 px. The operator reported fit RMS 0.21883 px. The locked camera uses the IMX219 1920×1080 10-bit sensor mode, ScalerCrop (688, 700, 1920, 1080), 960×540 XRGB8888 main stream, stride 3840 and identity transform. The sealed target has 9×6 inner corners and 18.4 mm square pitch.
