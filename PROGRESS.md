# Engineering progress

## D0-INIT-001 · 2026-11-28 (ICT)

The Day 0 scaffold contains the src-layout package, validated runtime profiles, calibration guard, three shell checks, simulation example, project skills and operating documentation. Stabilization, device drivers, GPU warp, encoder integration and full UML/SystemC modeling remain PLANNED.

| Verified during this task | Status | Evidence |
| --- | --- | --- |
| Private repo, owner holisurt and default branch main | PASS | GitHub CLI API and SSH-independent HTTPS remote query |
| Host toolchain and NumPy/OpenCV imports | PASS | `./scripts/check_host.sh`, exit 0 |
| TOML, profile validation, calibration guard and package layout | PASS | Six unit tests and two host integration tests via `./scripts/smoke_test_host.sh`, exit 0 |
| Synthetic identity/directional warp at 1280×720 | PASS | Exact pixel assertions in host integration test |
| SystemC C++17 compile/link and five events | PASS | Simulation ended at 166.665 ms, exit 0 |
| Four scoped skills and effective Codex configuration | PASS | Bundled validator and app-server `skills/list` / `config/read` |
| Integrated Wi-Fi AP capability | PASS | Read-only `iw` query. External adapter does not advertise AP. |
| Pi inventory on laptop | SKIPPED | No device-tree board model. Hardware acceptance remains open. |

## D0-HW-001 · December 2026 (ICT evidence)

PASS — reconciled board/access, camera, IMU, GPU context and standalone encoder evidence. Host baseline rerun passed 13 probes, 8 Python tests and the five-event SystemC example. Local archive comparison matched 17 files. Sustained PTS check passed at 30.0057 FPS and five IMU CSVs were independently summarized. See [handoff](reports/handoff/D0-HW-001.md).

BLOCKED — rigid extrinsics, motion-based temporal calibration and real stabilization quality pending the ordered bracket and calibration session. UNVERIFIED — concurrent acquisition, production GPU warp, GPU-processed hardware H.264, sustained integrated performance, demo connectivity and original assignment PDF.

## D1-CORE-001

PASS — native-rate world-to-camera gyro integration and explicit signed timing. Host smoke exit 0 with 16 unit and 2 integration tests plus SystemC. Recovered −35 ns and +25 ns on the scaled deterministic timing fixture. See [handoff](reports/handoff/D1-CORE-001.md).

## D1-CORE-002

PASS — validated typed calibration, bounded smoothing with exact tail drain, and reusable geometric warp request with OpenCV inverse sampling. Host smoke exit 0 with 24 unit and 2 integration tests plus SystemC. Alternating shake retained about 48.39% of the original interior amplitude with the slow test slope preserved. See [handoff](reports/handoff/D1-CORE-002.md).

## D1-CORE-003

PASS — deterministic stationary, shake and deliberate 720p30 scenarios, offline replay, software MP4, pose/warp lineage and quantitative evaluation. The verified run kept 150/150 frames per clip, with maximum orientation error 0.008251° and synthetic shake jitter reduction 51.55%. The deliberate clip retained 3.021 °/s of the intended 3 °/s and reduced jitter 51.53%. See [handoff](reports/handoff/D1-CORE-003.md).

## D1-CLOSE-001

PASS — 27 Python tests plus SystemC, complete three-scenario 720p30 demo, six strict decode checks, exact frame lineage and artifact review. Day 2 component integration can start. Rigid rig calibration and real evaluation remain BLOCKED. See [closure and Day 2 checklist](reports/handoff/D1-CLOSE-001.md).

## Day 2 pre-rig integration

- D2-ENV-001 PASS. Strict SSH, scoped archive deployment and Pi Python 3.13 tests. The native build uses operator-approved EGL/GLES package contents in a local SDK. [Handoff](reports/handoff/D2-ENV-001.md)
- D2-ACQ-001 PASS. Independent 360p, 540p and 720p camera capture at about 30.0059 FPS and zero sequence gaps. [Handoff](reports/handoff/D2-ACQ-001.md)
- D2-ACQ-002 PASS. Independent MPU6050 capture at 200.03 Hz with startup bias and timing evidence. [Handoff](reports/handoff/D2-ACQ-002.md)
- D2-SYNC-001 PASS for 360p bypass with 150 frames and 994 IMU observations. Physical clock fitting stays blocked. [Handoff](reports/handoff/D2-SYNC-001.md)
- D2-NATIVE-001 PASS. C++17 V3D warp built and exercised from Python on the Pi. [Handoff](reports/handoff/D2-NATIVE-001.md)
- D2-GPU-001 and D2-GPU-002 PASS. All 24 Pi CPU/GPU cases passed following the exact-texel shader correction. [Handoff](reports/handoff/D2-GPU-002.md)
- D2-ENC-001 PASS. Hardware H.264 marker propagation and 30/30 strict decode verified for each of the three visible profiles. [Handoff](reports/handoff/D2-ENC-001.md)
- D2-PREVIEW-001 SKIPPED for this session. The operator intentionally disconnected HDMI and deferred visual verification and preview-on benchmarks.
- D2-PIPE-001 PASS for headless operation. The optimized 720p replay passed 30.08 FPS steady, 150/150 strict decode and all synthetic quality gates. The overload run fully accounted for 76 dropped and 74 emitted frames. [Handoff](reports/handoff/D2-PIPE-001.md)
- D2-PERF-001 PASS. Six headless workloads per profile and a successful 720p30 120-second diagnostic with 3600/3600 decoded frames. The single independent startup bias rejection passed targeted retest with unchanged gates. [Benchmark handoff](reports/handoff/D2-PERF-001.md)
- D2-CLOSE-001 PASS for headless pre-rig scope. The HDMI work is SKIPPED as directed. Rigid calibration and physical quality remain blocked. [Final report](reports/handoff/D2-CLOSE-001.md)

## Day 2+ pre-rig hardening

- D2X-AUDIT-001 PASS. The measured-to-handoff source delta was documentation only. The initial evidence bundle is Git-ignored with an itemized manifest. [Audit findings](reports/handoff/D2X-AUDIT-001.md)
- D2X-ALG-001 PASS. Expanded analytic replay, same-crop tests and the three candidate settings passed on host and actual Pi V3D. Balanced settings remain unchanged. [Algorithm results](reports/handoff/D2X-ALG-001.md)
- D2X-NATIVE-001 PASS for validated contracts. Independent Python/C++ fault injection checked initialization, backpressure, lineage, storage and cleanup, with full host sanitizer runs outside ptrace. [Native verification](reports/handoff/D2X-NATIVE-001.md)
- D2X-IMU-001 PASS. Ten windows and 600 seconds of stationary observations passed with unchanged bias gates. [IMU evidence](reports/handoff/D2X-IMU-001.md)
- D2X-PROF-001 and D2X-OPT-001 PASS for controlled measurements. Direct readback remains the release path. Explicit libyuv I420 conversion reduced measured conversion time and passed H.264 marker and replay checks. [Profiling](reports/handoff/D2X-PROF-001.md) · [Optimization](reports/handoff/D2X-OPT-001.md)
- D2X-STRESS-001 PASS on `5b52e07` for the unchanged 900-second 720p30 video endurance gate. The first attempt failed the reporting RSS limit. The second completed the frame path but failed the verification deadline. Streaming the IMU summary and counting frames during one strict decode corrected these. Final result was 27000/27000 decoded, no video sequence gaps or queue drops, 56.0 °C maximum and flags `0x0`. Eleven IMU observation gaps above 10 ms remain recorded for investigation. [Reliability evidence](reports/handoff/D2X-STRESS-001.md)
- D2X-CLOSE-001 PASS for the headless pre-rig software scope. All 36 matrix commands passed at 360p, 540p and 720p. Host and final Pi each passed 39 unit, 9 integration and 3 native tests. 720p30 is validated for the diagnostic and synthetic workloads. The unpaced throughput and latency stretch targets remain unmet. Physical HDMI is SKIPPED and measured rig calibration is BLOCKED. [Day 2+ handoff](reports/handoff/D2X-CLOSE-001.md)

## Day 2++ IMU timing hardening

- D2XX-AUDIT PASS. All 11 original long intervals were aligned to surrounding IMU, camera and pipeline records. Video continued through the 440.18 ms observation gap. Legacy logs lack the scheduling and file-call detail needed to identify its cause.
- D2XX-SHORT PASS for video transport and fault containment. Scoped timing identified a burst-call outlier, a synchronous CSV delay and run-queue wait in separate trials. The bounded batched writer reduced median recording work on the acquisition lane. The isolated-process candidate showed no consistent advantage and remains in the experiment checkpoint. Measured replay rejects deterministic gaps of 10, 20, 50, 100 and 440 ms before producing output.
- D2XX-CLOSE partial acceptance. The monitored 900-second video run passed with 27000/27000 decoded, zero video drops, 54.5 °C peak and flags `0x0`. IMU continuity FAIL against the zero-gap target. The retained thread achieved 199.9728 Hz and zero software ID or queue losses. Twelve observation intervals exceeded 10 ms, with an 18.63 ms maximum versus 440.18 ms in the original run. Calibration remains BLOCKED. [Handoff](reports/handoff/D2XX-CLOSE-001.md)

## Temporary-rig roll experiment

- PASS for 540p30 preflight, host and Pi regression, and two complete 600-frame acquisition trials on the experimental branch. The operator confirmed the temporary mount and 180° orientation. The IMU windows contained no intervals at or above 10 ms.
- BLOCKED for the provisional fit. Both complete recordings showed insufficient image rotation and gyro excitation. Two direct-cue startup windows were rejected by the stationary bias gate before camera recording. The independent evaluation and HDMI comparison are pending. [Temporary-rig handoff](reports/handoff/TEMP-RIG-001.md)

## D3-ROLL-001 · Prototype V1 operator toolkit

- PASS on host. The Day 3 CLI adds operator-gated preflight, stationary gyro checks, orientation proof, roll capture, fit and independent offline evaluation. Host regression passed 43 unit, 17 integration and 3 native tests, plus SystemC. Synthetic data recovered both offset signs and produced same-crop comparison video with unchanged source footage.
- UNVERIFIED on Prototype V1. Pi deployment, physical preflight, final orientation, calibration and real quality await the operator. The next reviewed experiment is D3-PREFLIGHT-001. [Handoff](reports/handoff/D3-ROLL-001.md) · [Commands and gates](docs/DAY3_ROLL.md)

## D3B-B01/B02 · Bounded streaming and accepted-data replay

- Phase 3A PASS by Technical Lead review. Prototype V1 produced 43.304742% rotation RMS reduction on the held-out 540p30 clip. The checkpoint is `32e461d`; all 15 transferred run manifests and relevant provenance links passed local verification.
- Streaming PASS on host. All 600 source frames matched exactly, with zero quaternion and warp deltas against the same-host offline implementation. Re-encoded visuals gave 43.278712% RMS reduction, with 599 common pairs and zero invalid pixels. The 52 unit, 17 integration, 3 native and SystemC checks passed.
- D3B-B03 prepared. Host EGL parity passed on llvmpipe. Pi V3D replay and its paced/unpaced timing await the operator. Live capture, H.264 of stabilized output and processed HDMI remain PLANNED. [Phase B protocol](docs/DAY3B.md) · [Operator handoff](reports/handoff/D3B-B03.md)

## D3B-B03 closeout and D3B-B04 live roll

- D3B-B03 PASS on Pi at `34d6fd8`. Verified all 18 transferred files across three sealed runs. V3D parity retained 600/600 frames, 100% mask agreement and 8/8 synthetic cases. Steady processing was 39.0991 FPS unpaced and 30.0069 FPS paced. [Closeout](reports/handoff/D3B-B03-CLOSE.md)
- D3B-B04 software ready. Headless experimental live roll pins the accepted fit, checks the negotiated camera signature, validates fresh stationary bias and records independent acquisition and GPU outcomes. Host regression passed 52 unit, 26 integration, 3 native and SystemC checks. The accepted Phase 3A data retained exact CPU replay parity after the change.
- Pi live behavior remains UNVERIFIED. B04.1 is the next operator experiment. Headless stationary, motion and sustained experiments each await review of their predecessor. Processed HDMI, H.264 and independent live quality remain PLANNED. [Handoff](reports/handoff/D3B-B04.md)

## D3B-B04.2 IMU timing investigation

- B04.1 PASS on Pi. B04.2 FAIL on the zero-invalid-frame gate at `7779c69`, with 238/240 GPU completions, zero drops and 29.77777 steady GPU FPS. Both original manifests and the operator archive match. Active gaps affected source frames 61 and 67. The two long post-read spans at 875 and 900 had no overlapping logged warp call.
- Host audit separates 13 whole-CSV gaps, four active-window gaps and 12 gaps in the received pose stream. The 223 streaming frames had sensor-to-GPU completion P99 556.109 ms. The 15 shutdown frames had P99 941.810 ms. Operator comparison is ready with opt-in detailed timing and matched 8-second controls.
- Host regression PASS with 55 unit tests, 28 integration tests, three native CTests and SystemC. Phase 3A CPU parity remains exact. B04.3 is BLOCKED pending diagnostic review and a passing controlled B04.2 retry. [Investigation and operator commands](reports/handoff/D3B-B04-IMU-DIAG.md)

## D3B-B04-FIX-001

- Host matrix audit PASS. All 82 payloads across eight manifests and the archive copies match. The six runs contain 25 active gaps, and all 17 invalid frames align to mapped IMU gaps. GPU-on has a 195.341 ms recovery burst and 197.051 ms consumer delay for IMU sample 847.
- FIX-B at `67eb380` adds an opt-in 18-entry GPU FIFO with independent EGL ownership, explicit overflow and cancellation accounting. FIX-A adds a separately selectable C++17 MPU6050 polling worker and Python relay. FIX-C identifies a camera entry-to-first-callback period of 604–666 ms and documents a future pre-arm experiment.
- Host PASS for 56 unit tests, 30 integration tests, four native contracts, SystemC and Phase 3A replay with zero pose/warp deltas. Pi comparisons and offset validity are UNVERIFIED. B04.2 remains FAIL. Stationary confirmation and 60-second screening precede B04.3. [Operator matrix and gates](reports/handoff/D3B-B04-FIX-001.md)

## D3B native IMU temporal qualification

- The operator's formal native B04.2 and stationary 60-second screening at `ee0c30a` are PASS. The host audit matched 28 archive files and 26 manifested payloads, reconciled 240/240 and 1,800/1,800 GPU completions and found zero active gaps, invalid frames, drops and bypasses. The original Python B04.2 FAIL remains preserved.
- Host software supports two fixed-axis native offset estimates, a frozen candidate and a separate held-out validation with independent captures. The qualification seals refer to the immutable Phase 3A fit and the stationary runs. Phase 3A CPU pose/warp and Phase 3B host EGL replay passed. Native offset and its transfer to the GPU workload are UNVERIFIED. Native B04.3 remains BLOCKED pending operator measurements and Technical Lead approval. [Closeout, operator commands and gates](reports/handoff/D3B-NATIVE-TIME-001.md)

## D3B native GPU roll rollout

- Native raw timing PASS at −3 ms. Verified all seven transferred manifests and 46 payloads. Reprocessing matched both estimate peaks and the held-out −4 ms diagnostic peak. The original Phase 3A offset and historical failed B04 evidence remain preserved.
- Host implementation adds the matched GPU stationary control pair, a frozen-offset held-out diagnostic, actual live GPU/camera frame recording with serial post-capture H.264, and gated HDMI. The paired I420 arena is bounded to one 600-frame take, with an 18-entry output queue for the smoothing tail. Phase 3A regenerated visual quality and B03 host replay parity passed. Pi V3D workload transfer, moving-camera quality, post-capture encoding and HDMI under this revision remain UNVERIFIED. The next operator gate is the headless baseline. [Evidence and operator commands](reports/handoff/D3B-NATIVE-GPU-001.md)

## D3B HDMI preview

- Headless Pi PASS at `3bc8010`: 600/600 stabilized frames, 30.022362 FPS, zero active IMU gaps and 77.846031% roll RMS reduction. Verified 91 files across the six headless PASS seals and the original stationary HDMI FAIL seal. The HDMI failure delivered 104/600 preview frames while the paired GPU path completed all 600.
- Host reproduced frame starvation on a controlled 960×270 BGRA pipe without FFplay. The async sender delivered 600/600 frames with exact byte reconciliation on the sustained fast-reader run and dropped only whole unsent frames under a deliberate slow-reader workload. Host PASS for 89 unit tests, 31 integration tests, SystemC and four native CTests.
- The HDMI-only continuation verifies the accepted old headless chain, protected runtime hashes and an explicitly reviewed release scope. It keeps the 90% preview delivery gate. Pi preview throughput, physical smoothness and presentation latency remain UNVERIFIED. [Audit and operator protocol](reports/handoff/D3B-HDMI-001.md)

## Phase 3B closeout · PASS

- The project owner accepted the final Raspberry Pi 4 HDMI demo at 540p30 on the preview fix revision `914452f`. Reported results were 30.0127 FPS, 600/600 preview pipe writes, zero preview drops and 65.0007% roll RMS reduction. Native offset was −3 ms, maximum IMU interval was 9.320 ms, and mean sensor-to-pipe latency was 579.36 ms.
- The result covers roll only. Feature displacement RMS increased 24.94%, the final stationary phase was imperfect, and physical display latency was unmeasured.
- Preserved the six earlier headless PASS seals and the historical 104/600-frame HDMI preview FAIL. Verified 91 entries in those original manifests. The final `demo` and `evaluate-demo` sealed directories were unavailable locally at closeout, so their figures are recorded as owner-reported. Phase 3C has not started. [Final handoff](reports/handoff/D3B-CLOSE-001.md) · [Compact evidence](reports/evidence/phase3b/)

## D3B-LAN-001 · Experimental Ethernet preview

- Host PASS on `experiment/lan-roll-preview`. The 20-second synthetic UDP loopback muxed and decoded 600/600 frames with zero queue drops and zero missing PTS slots. Steady receiver filter cadence was 30.000 FPS. Host smoke, SystemC and four native CTests passed.
- The 540p30 native IMU and V3D roll workload retains its approved parameters and guards. The LAN sender defaults to hardware H.264 and reports separate queue, mux and timing metrics. Pi hardware encoding, Ethernet delivery and presentation are UNVERIFIED. [Deployment and operator handoff](reports/handoff/D3B-LAN-001.md)

## D3C-C01 · Prototype V1 camera intrinsics

- The operator reported LAN roll PASS on Pi from the Phase 3B follow-on. GPU, encoder and receiver retained 600/600 frames at 30.113 steady GPU FPS, with a 9.9045 ms maximum IMU interval and zero gaps/drops. Latency optimization remains pending.
- C01 software PASS on host. The checkerboard workflow verifies the accepted 540p30 camera signature, retains lossless originals, freezes a 20-view K/D fit, checks an independent eight-view holdout and seals each stage. Regression passed 92 unit tests, 35 integrations, SystemC and four native CTests. The opt-in LAN loopback was skipped in this run.
- SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED. Physical intrinsics remain UNVERIFIED. C02–C06 are PLANNED. [Operator commands and host verification](reports/handoff/D3C-C01.md)
- Added and checked a native-resolution landscape checkerboard PNG for the iPad Air 5. The operator protocol records the physical pitch on both display axes before capture. On-device presentation and imaging remain UNVERIFIED. [Display target instructions](docs/DAY3C_C01.md#ipad-air-5-display-target)
- C01 live preview is SOFTWARE READY. Host tests passed for one continuous fake-camera stream, two consecutive 60-frame SHOT windows and preview client disconnect/reconnect. The Pi session and tunneled presentation remain UNVERIFIED. [Preview commands](reports/handoff/D3C-C01.md)
- C01 corner supplementation PASS on host. The synthetic run recovered four missing extreme regions by replacing poses 05–08, verified the 16 retained PNGs against their source seal and passed refit after a simulated BOOTTIME reset. The operator reported original capture PASS 20/20 and original fit FAIL on coverage. The Pi source seal, corner retry and physical refit remain UNVERIFIED. [Deployment and operator handoff](reports/handoff/D3C-C01-CORNERS.md)
- C01 holdout upper-corner supplementation PASS on host. The synthetic workflow replaced poses 01–02, preserved all six retained PNGs, validated all eight with the original frozen K/D after a simulated reboot and rejected a valid-region replacement too close to a fit view. Full host regression passed. The operator reported an original holdout FAIL confined to the two upper regions with 24/24 grid cells and 0.27485 px RMS. The Pi seals and revalidation are UNVERIFIED. [Deployment and operator handoff](reports/handoff/D3C-C01-HOLDOUT-CORNERS.md)
- C01 physical PASS. Recorded development checkpoint `3f39238985fd0b874f7748d3ba271b93d9129116`. Strict SSH verified all five accepted validation payloads and manifest SHA-256 `08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f`. Pi deployment provenance is `d7b9d13a1ae0c6de58f3dfb00b02e2bd7540c49b`. The operator reported 0.21883 px fit RMS and verified holdout RMS was 0.2657297 px. [Verified provenance](docs/DAY3C_C02.md#input-and-acquisition)

## D3C-C02 · Rotational extrinsics and time offset

- SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED. Host synthetic tests recovered signed offsets −7 ms and +9 ms and the known rotational transform. Checked the frozen holdout boundary, reflected or transposed axes, one-axis excitation, IMU gaps and checkerboard corner reversal. Capture, fit and validation are sealed independently. C02 hardware acquisition and physical calibration remain UNVERIFIED. [Predeclared limits](docs/DAY3C_C02.md) · [Deployment and first operator take](reports/handoff/D3C-C02.md)

- C02 offline continuity diagnosis PASS. The exact Pi A/B replay reproduced estimate-A FAIL at frame 421 (YAW) and exposed estimate-B FAIL at frame 339 (PITCH). A rejected four >1 px pose candidates at frame 417, then lost detection for four frames. B lost detection for five frames. The sealed raw-frame montages show directional smearing with the board in frame. Calibration remains FAIL on this pair. [Offline replay and evidence](reports/handoff/D3C-C02-CONTINUITY.md)
- C02 short shutter trial is SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED. It compares current auto exposure and a 9 ms request with automatic gain using identical 960×540/30 FPS camera profiles and matched PITCH/YAW cues. Host tests checked actual exposure/gain metadata, complete-corner rates, miss streaks, seals and out-of-range handling. The operator reported re-verifying the previous C01 and C02 manifests after reboot. Pi shutter measurements remain UNVERIFIED. [Deploy and operator commands](reports/handoff/D3C-C02-SHUTTER.md)
- C02 fixed-shutter trial PASS on Pi. Verified 15 payloads at seal `06968142f5c529481fe4592f018edcb73c041a0c5c520a409066b8c6649eaf70`. Fixed exposure was 8998 µs throughout, with 240/240 motion detections and no losses. Auto gave 127/240 and a 14-frame loss streak. Host tests passed for fixed 9 ms through all C02 capture roles, measured-range enforcement and matching exposure profiles across A/B, frozen fit and holdout. The new 28-second capture is UNVERIFIED on Pi. [Evidence, deployment and operator commands](reports/handoff/D3C-C02-FIXED-CAPTURE.md)

## D3C-C03 · Three-axis offline CPU

- **SYNTHETIC PASS.** The CPU reference reuses quaternion integration and smoothing with C01-style lens rectification, a common evaluation mask and a crop-matched raw view. The 150-frame XYZ fixture reduced decoded landmark RMS from 59.80 to 5.75 px and reduced angular RMS on each axis. The measured entry point rejects C02 FAIL, fit-only and diagnostic artifacts. Physical C03 replay remains blocked pending an accepted C02 calibration. [Reference video, report and reproduction](docs/DAY3C_C03.md)
- C03 XYZ CPU audit ZIP PASS. Verified all 13 original checksums, all 14 package checksums after extraction and full decoding of the 150-frame comparison. The archive keeps the original manifest and documents its three omitted standalone videos. [Audit ZIP](outputs/C03-XYZ-CPU-AUDIT-20261217T213727Z.zip)

## D3C-C04 · Offline CPU/GLES warp parity

- **HOST SYNTHETIC PARITY PASS.** C03 CPU reference `6ccf5d9c9d42e10fdb22b8eda439063f9b3606a9` reproduces the audited manifest byte for byte. On llvmpipe, all 390 frames passed pre-encode parity, including all 150 XYZ frames. XYZ MAE was 0.172 levels, maximum was 5, and final and geometric masks each differed at 11 of 77,760,000 pixel-frame positions. Pi V3D parity and timing remain unmeasured. [Results, worst frames and reproduction](reports/handoff/D3C-C04.md)

## D3C-C05 · Paced synthetic XYZ headless replay

- **PI SYNTHETIC REPLAY PASS.** The full sealed host C03 XYZ clip ran on Pi 4 with the accepted C04 V3D library and mem2mem H.264 encoder. All 150 pre-encode frames passed C04 parity and all 150 decoded frames matched source ID and PTS. No drops. Input cadence was 30.000 fps and steady submission was 29.999 fps. Steady lookahead and processing-to-pipe P95 were 500.003 and 20.753 ms. EOF flushed 15 frames. The source and result SHA-256 seals were verified. C02 calibration remains FAIL. [Handoff, earlier cadence failures and reproduction](reports/handoff/D3C-C05.md)

## D3C-C06 · Synthetic XYZ LAN replay

- **PI SYNTHETIC REPLAY PASS.** Both the direct STABILIZED 960×540 clip and the synchronized two-panel 540p30 run delivered 150/150 frames over MPEG-TS/UDP with exact sender/receiver bytes, decode hashes and PTS. Receiver steady cadence was 30.297 and 30.282 fps. Preserved three paired runs that failed cadence and qualified the original RAW source panel with the same C05 stabilized geometry. C02 calibration remains FAIL and physical presentation was outside the test. The legacy roll-only UDP loopback passed 600/600. [C06 handoff](reports/handoff/D3C-C06.md)

## Experimental live XYZ · 2026-12-18 (ICT)

- **Deployment PASS.** The opt-in Pi 4 sender used the approved experimental profile and verified C01 geometry, V3D and the bcm2835 H.264 hardware encoder. The final paired Ethernet trial decoded all 414 frames sent, with exact TS parity and matching RAW/STABILIZED IDs. Paired qualification **FAIL** at 29.546 observed steady fps and six unsupported poses on 420 captured frames. The direct trial decoded 420/420 at 30.115 fps and failed the live IMU gap check. C02 remains FAIL. [Live results and operating commands](reports/handoff/D3C-EXPERIMENTAL-XYZ-LIVE.md)

## Project 16 final submission · 2026-12-18 (ICT)

- Media and transport audit **PASS**. The final movement trial captured 420 frames and sent and decoded 416. The sealed sender log marks four unsupported poses at IMU discontinuities. The original LAN TS matches the sender tap, and its playback MP4 reproduces every decoded frame. The offline comparison contains 840 frames from the same real Estimate A used to fit the experimental profile. C02 remains FAIL. [Runbook](docs/EXPERIMENTAL_XYZ.md) · [Course results](reports/PROJECT16_RESULTS.vi.md) · [Downloads and provenance](reports/evidence/project16-demo/README.md)

## XYZ-CPP-RUNTIME

- Implemented the standalone C++ replay, live sender and UDP receiver beside the release runtime. Bound the port to the verified V2 launcher and sealed C01 intrinsics.
- PASS for native builds on laptop and Pi 4, synthetic and sealed real-capture parity, same-crop comparison video, sealed Ethernet receiver loopback, and 30-second stationary native Pi capture through V3D and hardware H.264. Compared paced and unpaced workloads with the released hybrid components. Physical display latency and moving-rig live validation remain UNVERIFIED.
- [Runtime guide](docs/XYZ_CPP_RUNTIME.md) · [Benchmark and handoff](reports/handoff/XYZ-CPP-RUNTIME.md)

## XYZ-CPP-PAIRED

- Reproduced steady-state paired FIFO overflow at 354/900 acquisitions on Pi. Replaced per-frame RAW perspective warp with bit-exact fixed-crop sampling and measured queue recovery at unchanged capacity.
- PASS for paired and stabilized stationary 30-second live trials. Both received all 900 H.264 frames with exact Ethernet TS bytes and source IDs. Host and Pi CTests passed 6/6. Both panels matched IDs on sealed motion replay. The moving-rig live presentation remains UNVERIFIED. [Measurements and handoff](reports/handoff/XYZ-CPP-PAIRED.md)

## XYZ-CPP-PAIRED-JUMP

- Matched the original sender TS to `live.CYqmxf` and traced five recorded image jumps to IMU segment cuts with valid poses on both sides. Replayed all 900 logged homographies from the live motion ledger.
- The shared C++ correction now fades to the same crop on both sides of an internal cut. The two main warp steps fell from 6.589° and 4.472° to numerical zero in replay. Host and Pi CTests passed 6/6, and the sealed single-panel 840-frame regression matched decoded pixels and pose/warp ledgers exactly.
- PASS for stationary paired and stabilized trial Ethernet streams with 900/900 per layout, exact TS parity, source ID parity and zero queue overflow. Moving-rig validation after the fix is UNVERIFIED. [Investigation, diff and commands](reports/handoff/XYZ-CPP-PAIRED-JUMP.md)

## XYZ-CPP-GAP-TRIAL-760

- Matched `received(3).ts` to sender `live.XK2Y9X` by SHA-256. Three recorded image jumps near frame 760 occurred with full smoothing windows and full strength in the same continuous IMU segment. The logged rotation-only correction predicts 47–55 px of board movement while the RAW track turns.
- Replayed 900/900 logged homographies and verified both panel IDs. Host CTest passed 6/6. The sealed single-panel regression retained all 840 decoded frames with identical pixel digests and pose/warp data.
- No further runtime change. The remaining image/IMU disagreement has no validated timing, calibration or code correction from this capture. [Evidence and reproduction](reports/handoff/XYZ-CPP-GAP-TRIAL-760.md)

## XYZ-CPP-PAIRED-CROP

- Fused the additional 832×468 center crop into both paired sampling transforms. Host and Pi CTests passed 6/6. Sealed moving replay kept 840/840 paired IDs and cleared the render-mask border on all 840 frames. The stronger gap-trial pose replay retained invalid pixels on 43/900 frames.
- PASS for the original single-panel framing, with exact frame lineage, poses, homographies and decoded digests on the 840-frame regression. Both new stationary Pi Ethernet paths passed 900/900 with exact TS parity, correct panel IDs and no FIFO overflow. Moving-rig use on the crop deployment remains UNVERIFIED. [Implementation, measurements and commands](reports/handoff/XYZ-CPP-PAIRED-CROP.md)
- Release candidate verification PASS. The clean index export built and passed 6/6 host CTests. Its complete native source tree and demo profile match the tested Pi deployment byte for byte. The [runtime guide](docs/XYZ_CPP_RUNTIME.md) now covers C01 retrieval and deployment from the tagged source.

## CPP-XYZ-CLEANUP · 2026-12-21 (ICT)

- C++ XYZ is the README entry point. The [runtime guide](docs/XYZ_CPP_RUNTIME.md) pins the paired crop source, C01 asset and sealed replay input, and records the Pi build, Ethernet live ports and Python rollback. The [archive index](archive/) maps retired experiment paths and their dependencies.
- Host PASS for clean-source build and install, 6/6 CTests, paired and stabilized 840-frame replay with exact tag parity, the 900-frame receiver loopback and the Python/hybrid regression. The synthetic native contract passes. Exact synthetic cross-language parity at IMU cuts fails on both the tag and cleanup due to the tag's native correction fade.
- Pi live on the cleanup checkout remains UNVERIFIED. C02 remains FAIL. The original worktree's 26 C02 files, index and stash match the preserved snapshot. [Verification and handoff](reports/handoff/CPP-XYZ-CLEANUP.md)

## CPP-XYZ-MAIN-HANDOFF · 2026-12-21 (ICT)

- PASS for anonymous default HTTPS clone and independent downloads of the C01 TAR and Python rollback ZIP. Verified the deployment TAR and all five C01 payloads. Corrected the rollback ZIP checksum and checked its launcher against the native profile.
- PASS for the separate 11-payload capture archive, fresh extraction, host build/install, six CTests and 840/840 replay in each layout. The current C++ workflow and the separate capture handoff are linked from the README.
- Pi live remains UNVERIFIED for this update. C02 remains FAIL. [Handoff evidence](reports/handoff/CPP-XYZ-MAIN-HANDOFF.md)
