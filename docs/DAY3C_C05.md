# C05 paced headless XYZ replay

C05 admits the 150-frame host-generated synthetic XYZ fixture from the audited
C03 run. It requires the accepted Pi C04 V3D parity bundle and the exact native
library tested there. The CLI checks both complete seals, their linkage to the
audited CPU and GPU revisions, the native library digest and the actual
renderer. The accepted C04 stationary clip also came from the host. Generating
stationary on the Pi had failed the C03 marker self-check at 0.987 px RMS
against a 0.75 px limit, before warp parity scoring. C05 reuses the original
XYZ clip directly.

C02 remains calibration FAIL. Estimate A retry passed acquisition, tracking
and excitation. Its residual was 0.932° RMS / 1.909° P95, and the offset
sensitivity interval spanned 54 ms and reached +40 ms. C05 opens the Pi
render node and /dev/video11 mem2mem encoder. It has a synthetic-only entry
point gated by the exact C03 seal. A measured XYZ path requires accepted
C02 calibration.

## Pipeline and acceptance

The 960×540 clip admits decoded frames at absolute 30 fps PTS deadlines on
the monotonic performance clock. The sealed 200 Hz gyro samples are validated
and mapped to camera quaternions before pacing, with
`t_camera = t_imu + offset` and the C03 +7.25 ms offset. Video prefetch uses the
Phase 3B replay worker with a seven-frame bound. Pose smoothing is updated
during replay with C03's ±15-frame window and its clipped start and end rules.
The first output uses frames 0–15. A normal release uses the 15th future
frame. At source EOF the tail is released in order with shrinking future
support. This fixed run has one clip and one timestamp epoch.

CPU rectification, the 1.12× crop, and C04's shared sampling validity rule
apply before hardware H.264 encoding. The packed fixed-point remap uses OpenCV's same linear interpolation.
The sealed fixture has full rectified source support. Its GPU geometric mask
can be passed through directly, and the audit checks exact equality against
the explicit C04 projected-support mask for every frame.
The 16-frame lookahead queue and the
synchronous encoder pipe exert backpressure. The implementation retains the
actual submitted BGRA frames and geometry masks in a preallocated audit arena
outside the application queues. It scores them against CPU using the sealed
C03 pose ledger and freshly decoded source images after the paced workload.

A passing run requires exact lineage and decoded H.264 count/geometry/rate/PTS,
zero dropped frames, and 150 passing C04 per-frame parity checks. Both source
admission and steady pipe submission must sustain at least 29.7 fps,
following the Phase 3B replay cadence tolerance. Steady output timing excludes
the first 15 clipped-history outputs and the 15 EOF outputs. Each frame uses
unchanged C04 thresholds of MAE ≤0.75, P95 ≤3, P99 ≤4 and maximum ≤12 in 8-bit
units, each mask mismatch fraction ≤0.0001 and landmark maximum ≤0.35 px.
Invalid samples must be black and live-window pose matrices must match the
sealed C03 ledger within 1e-8 per element.

## Timing and reproduction

On the Pi, place the full C03 and C04 bundles and the C04 native library in a
separate run directory as `c03/`, `c04/` and `libevs_gpu.so`. Run the following
from the clean C05 checkout in `checkout/`.

```bash
(cd ../c03 && sha256sum --strict -c SHA256SUMS)
(cd ../c04 && sha256sum --strict -c SHA256SUMS)
env -u LIBGL_ALWAYS_SOFTWARE -u GALLIUM_DRIVER -u MESA_LOADER_DRIVER_OVERRIDE \
  EGL_PLATFORM=surfaceless EVS_I420_BACKEND=libyuv PYTHONPATH=src:. \
  PYTHONDONTWRITEBYTECODE=1 python3 -m scripts.day3c_headless \
  --reference ../c03 --parity ../c04 --library ../libevs_gpu.so --output ../replay
(cd ../replay && sha256sum --strict -c SHA256SUMS)
```

`frame-ledger.csv` records original source ID, camera timestamp, source and
decoded output PTS and per-frame intervals. `metrics.json` reports separate
lookahead hold, time after readiness, rectification, native warp, I420 and
encoder pipe timings. Native upload and draw measure CPU submission.
Synchronized readback can absorb outstanding GPU work. The per-frame
latency boundary is the complete write to the FFmpeg input pipe. FFmpeg
reports batched encoder progress at 0.5 s intervals on CLOCK_BOOTTIME, and
encoder/mux drain is measured separately. Clip throughput through final
mux includes startup lookahead and tail flush. The CPU audit, strict decode
and checksum generation are outside the paced interval.
