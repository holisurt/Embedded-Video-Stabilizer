# EXP05C3C1 — CPU2/direct replay latency profiling

## Objective and scope
Use the successful sealed EXP05C3B run `run_20261222_145008_vjz8myvo` to investigate why
synthetic 720p CPU2 has almost no unpaced headroom. Retain the original 540p replay as
control. Do not modify sources, calibration, IMU, profiles, shaders, or encoder.
No rebuild, no new camera capture, no full-frame CPU readback or audit dumps. The original
video at 540p and the pre-existing scaled/re-encoded 720p video differ in decode complexity.
Cross-resolution changes are descriptive, not attributable solely to pixel count.

## Running
Run `bash exp05c3c1.sh` on the original Pi with C3B artifacts intact and 2 GB free.
Default 3 paired repeats per pace (12 runs total); C3C1_REPEATS=1 for a smoke test,
C3C1_REPEATS=2 for 8 runs. Pair order alternates by repeat and pace. Keep any other
encoder clients stopped. Keep the Pi's cooling, power and CPU policy unchanged.
Previous input and distribution checksums, 840 frame decisions, encoder IDs,
buffer-return ownership, V3D direct path, no image readback or copy, exact YUV decoded
frame hashes against C3B CPU2 at the SAME resolution, and timing identities are gates.
No contention-generating resource poller is added. For each run temperature and
throttle flags are sampled before and after replay. A thermal flag causes REVIEW.
PASS verifies correctness, not FPS targets. Failed runs preserve logs.
CPU2 means OpenCV configured with two threads, not that the whole process uses only two cores.

## Outputs
- summary.txt: console summary, key per-run and median metrics.
- run_summary.csv / median_summary.csv: individual repeats and median of run statistics.
- verification.json: reference provenance, correctness and thermal gates, all distributions.
- Each run: original runtime ledgers, frame_profile.csv, stage_profile.csv, tail_frames.csv,
  profile_summary.json. Framehash outputs are written outside the runtime timing.
- EXP05C3C1-evidence.zip: small CSV/JSON/text evidence (no H.264 or raw audit dumps).
  Full streams remain on Pi. No historical run is overwritten.

## Timing definitions
All stage calculations use the existing monotonic timestamp ledger. Quantiles are on
825 full-lookahead frames (IDs 0..824); last 15 drain frames remain in frame_profile.csv
but are excluded from those distributions. No extra warm-up exclusions. All durations
are ms in generated profiling CSV, and over_33ms_pct uses exactly 1/30 second per frame.
Separate producer and render threads overlap, so do not add their stage times as
serial end-to-end latency. Decode_read is the blocking FFmpeg pipe read, not isolated
decoder execution; producer_work = decode_read + rectification, not full producer cycle.
Input_queue is live-input instrumentation and may be zero in replay.
GPU draw_submit is API submission; gpu_finish includes GPU completion wait. Count is
the existing exact reduction, small readback, synchronization and CPU summation.
Warp_other = warp - slot_wait - input_upload - mask_upload - draw_submit - gpu_finish
- valid_count. It includes CPU support-mask generation and other uninstrumented
overhead; do not claim it measures only mask computation. Partial validity groups
describe output valid pixel count, not which support-mask fast path ran.

For each frame:
- outside_capture = post_lookahead_ready + render_queue_wait + warp + submit_path +
  submit_to_capture.
- arrival_capture = lookahead_arrival_span + outside_capture.
- render_service = warp + submit_path; qbuf_with_lock is a sub-interval of submit_path.
- buffer_return overlaps encoder activity; never add it to submit_to_capture.
- The future frame's arrival is after decode and pacing, before its rectification;
  post_lookahead_ready can therefore include future-frame rectification and pose work.
  It is not just smoothing time.
- Lookahead is 15 source frames, nominally 500 ms at 30 FPS. The measured arrival span
  can differ because of replay pacing or backlog. Unpaced arrival latency is not
  camera latency. No absolute camera-to-display latency is measured.

P95 and P99 are interpolated per-run quantiles; the across-run statistic is the
median of each per-run statistic, not a pooled distribution. Percentiles of stages
cannot be added to estimate the P95 of a sum. The slowest 5% of outside_capture
frames are selected jointly; tail_mean_ms breaks down those exact frames, for
which stage means are additive. Queue first/last 100 P95 and observed-time drift
help detect backlog. Drift is relative to each run's first frame and observed
source timeline; for unpaced runs it is not a deadline measure.
Elapsed FPS = 840 / runtime elapsed seconds (startup/drain included). Submit FPS
uses full-lookahead consecutive submit intervals; capture FPS uses all 840 output
capture timestamps. Headroom = (elapsed FPS / 30 - 1) x 100; interpret primarily
in unpaced cases. CPU self/children are process-tree CPU time divided by elapsed
wall time, normalized to one core (400% is four fully busy cores), not system CPU.

## Next decision after evidence
If the dominant post-lookahead cost is valid_count, isolate and audit an exact
count reduction candidate next. If producer_work/rectification is limiting, test
an optimization of the CPU input stage. If warp_other is large, instrument mask
generation before altering it. If queueing dominates, address service time or
backpressure; do not drop frames simply to pass the benchmark. Keep pixel/pose
verification and later qualify reduced lookahead and real 720p calibration separately.
