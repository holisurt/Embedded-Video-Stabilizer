# D1-CLOSE-001 — Day 1 acceptance and Day 2 entry

**PASS** — offline algorithms, synthetic datasets, decode, numerical gates and hardware evidence reconciliation. The local checkpoint status is recorded separately below. The scope ends before Pi integration.

| Milestone | Status | Evidence |
| --- | --- | --- |
| D0-HW-001 | PASS | 17 archive matches, camera PTS rerun and five IMU CSV summaries. Operator component evidence attributed. [Handoff](D0-HW-001.md) |
| D1-CORE-001 | PASS | Analytic axis/sign/order and both signed offsets. Bounds and gap rejection. [Handoff](D1-CORE-001.md) |
| D1-CORE-002 | PASS | Proper calibration, zero-strength and constant-pose checks, symmetric window and bounded drain, marker direction and invalid mask. [Handoff](D1-CORE-002.md) |
| D1-CORE-003 | PASS | 3 × 150 raw/stabilized frame pairs at 720p30, all gates and six strict FFmpeg decode checks. [Handoff](D1-CORE-003.md) |

## Reproduce and locate evidence

```bash
./scripts/check_host.sh
./scripts/smoke_test_host.sh
./scripts/reproduce_day1.sh fresh-run-id
git diff --check
```

The verified run used `verified` as its run ID. Inputs and source provenance are in `data/day1-verified/{stationary,shake,deliberate}/`. Outputs, full diagnostics and JSON gates are in `outputs/day1-verified/{stationary,shake,deliberate}/`. `outputs/day1-verified/timing.txt` records the 17.98 s full run. Compare the raw crop-matched panel and stabilized panel in each `comparison.png`. All generated artifacts are Git-ignored.

## Day 2 entry checklist

| Task | Entry state | Evidence required to exit |
| --- | --- | --- |
| Picamera2 acquisition | PLANNED, camera path verified independently | Record mode, orientation, frame buffer order, exposure, original sensor timestamps, associated host clock, timestamp event and frame ID continuity. Establish the documented 720p30 mode. |
| MPU6050 acquisition | PLANNED, independent sampling verified | Confirm I2C bus 1/address 0x68 and exact setup. Record data-ready/read semantics, original sample IDs, range/sensitivity, bias session, measured rate, gaps and plausible loss. |
| Concurrent sensor capture | UNVERIFIED | Run camera and IMU under concurrent component and full-system load. Verify clock compatibility, jitter, gap and loss bounds. Preserve raw time domains, reference points and timestamp uncertainty. Relative rpicam PTS cannot map absolute IMU times. |
| Calibration provenance | Ready for session schema | Record rig and dataset ID, intrinsic calibration and residuals, selected planes and rectification, stationary bias provenance and signed clock map evidence. Keep synthetic, provisional and measured evidence distinguishable. |
| EGL/GLES homography | PLANNED, context available | Consume the shared inverse geometry and match pixel centers, texture origin, matrix direction, interpolation, masks and valid area. Identify hardware renderer, errors and readback path. |
| CPU/GPU equivalence | UNVERIFIED | Check identity, directional marker oracles, center zoom and invalid regions for identical frames and requests. Agree edge/sample tolerances and report mismatches and device timing. |
| Processed-frame hardware H.264 | PLANNED, standalone encoder verified | Verify path from GPU-processed frames to /dev/video11. Record converted input format, ownership/plane sizes, encoder settings and PTS. Decode and prove that warped image content reached the encoder. |
| Bounded queues and ownership | PLANNED for Pi | Define producer/consumer ownership across camera, GPU and encoder, retention/release and stage drop IDs. Account separately for driver buffers, lookahead and EOF drain. |
| Full-system performance | UNVERIFIED | On the Pi measure sustained capture/output FPS, end-to-end and stage latency, utilization, memory, temperatures, throttle flags and losses with denominators. Distinguish camera and standalone encoder results from the processed pipeline. |
| Rigid-rig calibration and real quality | BLOCKED | Fit the ordered bracket before real extrinsic and motion-based temporal calibration. Collect synchronized motion and assess same-source real quality only after the clock/geometry fit is verified. |
| Demo connectivity | UNVERIFIED | Verify private hotspot and Ethernet fallback with local operation independent of upstream Internet. |

**Readiness** — component integration is ready to start on the Pi using the Day 1 CPU reference. Rigid calibration and real quality are blocked pending the mount and calibration session. Real-time integrated performance, zero-copy and GPU-to-hardware-encoder behavior still require evidence.

## Git and review

Start state was clean `main` at `ce6a63077d6144c01a740099e380aefe79581647`. The recorded synthetic runs used the Day 1 working tree. The final review covered 30 scoped UTF-8 files, with an explicit scan for credential signatures, media/binaries, large files and whitespace errors. Python source parsed with Python 3.13 grammar and ran on Python 3.14.4. Native Python 3.13 execution remains UNVERIFIED. The comparison image was visually checked and confirms the raw/stabilized layout. The session's default sandbox denied index writes. Checkpoint creation requires write access to the repository Git directory. No remote publication was requested.
