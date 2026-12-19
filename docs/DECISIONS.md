# Architecture decisions

Accepted describes a baseline engineering decision. Proposed decisions await measurements or review. Pending decisions need physical evidence or operator approval. Superseded records retain the old state.

| Decision | Status | Rationale and validation |
| --- | --- | --- |
| ADR-01 Raspberry Pi 4 target | Accepted | The board is available and fits the working requirements. Rev 1.5, 4 GB and Raspberry Pi OS Lite ARM64 confirmed by the operator. |
| ADR-02 Camera Module 2 V2.1 | Accepted | IMX219 capture and relative PTS cadence verified. Absolute acquisition timestamp semantics remain open. |
| ADR-03 Rotation-only MVP | Accepted | Scope fits the short sprint and gyro measurements. Document translation, parallax and rolling-shutter limitations in evaluation. |
| ADR-04 Offline-first development | Accepted | Use deterministic synthetic inputs and replay, with NumPy/OpenCV numerical reference independent of Pi hardware. |
| ADR-05 EGL/OpenGL ES backend | Accepted | The Pi backend must provide a real OpenGL ES context. V3D shader and readback passed component testing. Homography equivalence and throughput remain open. ModernGL has no role in the baseline. |
| ADR-06 Hardware H.264 | Accepted | The standalone V4L2 M2M path passed on /dev/video11. Require verification for GPU-processed frames and record encoder/device evidence. FFmpeg or GStreamer may handle muxing. |
| ADR-07 Fixed lookahead and crop | Proposed | Start at 720p30, 15 future frames, strength 0.5, 1.15 crop zoom, capacity 24, explicit black border and 4 Mbps. Measure latency, memory, crop and sustained throughput before tuning. |
| ADR-08 IMU selection | Accepted | MPU6050 GY-521 selected on I2C bus 1 at 0x68, nominal 200 Hz. ICM-42688-P remains an alternative profile. Concurrent acquisition requires separate verification. |
| ADR-09 SystemC timing modeling | Accepted | Use SystemC with C++17 for timing and concurrency. The five-frame example validates the toolchain. Develop the product model and UML deliverables during implementation. |
| ADR-10 Independent demo network | Proposed | Integrated Wi-Fi advertises AP mode, and external Wi-Fi is the proposed upstream. Test Pi connectivity without upstream and retain Ethernet as a fallback. |
| ADR-11 Prior DietPi image | Superseded | Raspberry Pi OS Lite ARM64 boot and access verified by operator. |
| ADR-12 Day 1 timestamp handling | Accepted | Require comparable clock scale and epoch, explicit event and quality, constant signed offset and strict ordered coverage. Integrate endpoint mean body rates natively before frame-time SLERP. Preserve references for later drift investigation. |
| ADR-13 Day 1 CPU geometry | Accepted | Hemisphere-aligned quaternion component mean in a clipped symmetric frame window, blended by SLERP. Use explicitly rectified pinhole input, a forward request with centered zoom and inverse CPU sampling with an exposed valid mask. |
| ADR-14 Day 1 offline recording | Accepted | Version 1 replay requires per-frame CFR container lineage and independently preserved sensor timestamps. Use labeled software MP4 for offline evidence and publish completed new directories. Quantitative acceptance uses synchronized synthetic ground truth and an image marker on crop-matched decoded video. |
| ADR-15 Hybrid Day 2 runtime | Accepted | Retain Day 1 numerical methods and orchestration in Python. Use a narrow C ABI and caller-provided planes for persistent C++17 EGL/GLES3 shader processing. Start with explicit copies and persistent V4L2 M2M FFmpeg. Keep SystemC dedicated to modeling. |
| ADR-16 Pre-rig mode guard | Accepted | Synthetic replay uses only its matching synthetic calibration. Live bypass and labeled diagnostic translation exercise separate camera/IMU devices. The calibrated live mode is disabled until a future rigid-rig task. |
| ADR-17 Multi-resolution profiles | Accepted | 640×360, 960×540 and 1280×720 at 30 FPS. Provisional 1, 2 and 4 Mbps bitrates, respectively. Emit actual stream geometry and require calibration provenance specific to the image coordinates. |
| ADR-18 IMU continuity and recorder ownership | Accepted | Use host observations and explicit loss accounting. Measured replay stops on intervals at or above 10 ms. Keep diagnostic video independent of the reported continuity target. Move CSV writes off the acquisition lane with a fixed batch queue and fail explicitly on overflow or I/O error. Keep the thread acquisition implementation after comparing the isolated-process candidate. |
| ADR-18 Explicit libyuv I420 option | Accepted | Preserve OpenCV as the encoder conversion default. An explicit `EVS_I420_BACKEND=libyuv` uses the Pi's existing library, with verified I420 layout, marker and decoded replay quality. |
| ADR-19 Keep client-memory GLES readback | Accepted | Mapped PBO regression in paired Pi trials exceeded the gain from an additional fenced slot. The experimental build is separate, and release rendering keeps direct readback, exact texels and valid-mask behavior. |
| ADR-20 Prototype V1 roll experiments | Accepted for operator workflow | Reuse the 540p30 experimental roll backend for the selected cardboard Prototype V1. A fresh stationary validation and operator-confirmed orientation gate capture. Sealed run manifests bind the calibration source and independent evaluation to the same rig setup and preserve raw data. The roll fit remains provisional and follows the existing production calibration boundary. |
| ADR-21 Bounded experimental roll streaming | Accepted for recorded replay | Use the Phase 3A centered geometry and clipped symmetric smoothing on bounded pose and frame buffers. Discontinuities split pose support and each new segment starts from identity. Record invalid and drop outcomes explicitly. Require recorded CPU parity before V3D replay and operator-reviewed V3D evidence before experimental live integration. |
| ADR-22 Headless experimental live roll ownership | Accepted for host implementation | Keep capture producers independent of the EGL consumer, cap each queue, require the accepted camera signature and a new stationary bias per run, and retain original observations plus per-frame GPU outcomes. Gate the short runs and sustained experiment separately. Preview and encoder workers await their own integration. |

### B04 recovery dispatch and native acquisition candidates

The matrix records a 195 ms synchronous smoothing drain and a 197 ms IMU dequeue delay. For the dispatch experiment, move only completed roll decisions to a bounded FIFO and create, use, and close EGL on its worker. The sensor consumer keeps pose ownership. A full FIFO fails the run with an explicit outcome and health cancellation lets the current native call return before closing the ledger. A separate acquisition experiment keeps the Python baseline and tests a native polling worker using the same register, wait and timestamp boundaries. The native worker has no Python callback. Offset validity and Pi timing remain separate operator gates. See the B04-FIX-001 handoff for the test matrix.

### ADR-23 Effective timing scoped to native acquisition and workload

Accepted for host implementation. Preserve the immutable provisional Phase 3A axis and Python effective offset. Qualify the native effective offset using the fixed axis, two matched raw H.264 captures, a deterministic frozen candidate, and a separate held-out score. Seal the result with stationary, source, binary and capture provenance. Require a matched GPU-workload check and explicit Technical Lead approval before enabling native motion. [Qualification protocol](../reports/handoff/D3B-NATIVE-TIME-001.md)

### ADR-24 Bounded paired evidence for native GPU timing and quality

Accepted for host implementation. The staged native GPU CLI pins the approved raw timing artifact and the measured native binary hashes. An independent output worker retains the identical source frame and actual GPU readback as I420 in a fixed 20-second arena, with an 18-entry queue to absorb the 15-frame smoothing tail. Hardware H.264 runs serially after the timed live stage. Report matched stationary overhead before the moving diagnostic, and bind each moving stage to Technical Lead review of its sealed predecessor. Preview has a separate stationary check and a workload-specific holdout. [Native GPU operator protocol](../reports/handoff/D3B-NATIVE-GPU-001.md)

### ADR-25 Asynchronous HDMI pipe with explicit release continuation

Use a bounded dedicated writer for FFplay rawvideo, finish a partial frame before starting another, and drop whole incoming composites when the queue is full. The preview software reports exact pipe accounting separately from HDMI presentation. Reuse the pinned accepted headless result only through the explicitly reviewed HDMI-only scope digest and unchanged protected runtime fingerprints. [HDMI release audit and protocol](../reports/handoff/D3B-HDMI-001.md)

### ADR-26 LAN roll preview experiment

Use one full-height paired composite and one live H.264 encoder, downstream of the existing matched native GPU callback. A bounded composition queue and the existing bounded preview writer isolate rawvideo pipe backpressure. Report FFmpeg mux counts, receiver filter counts and same-clock latency at their respective observation boundaries. The Ethernet workload has its own operator trial and evidence directory. [Operator handoff](../reports/handoff/D3B-LAN-001.md)

### ADR-27 Prototype V1 intrinsics and independent holdout

Capture checkerboard images in the accepted unwarped 540p30 main stream. Bind geometry to the sealed Phase 3A camera signature and keep all attempted PNGs. Fit one five-coefficient OpenCV pinhole model on the designated 20-view fit set. Freeze it before eight new holdout captures and score held-out corners independently of each view's pose solution. Publish an intrinsics-only artifact after the holdout passes. [C01 contract and gates](DAY3C_C01.md)

A C01 corner retry may derive a fresh 20-view fit set from a sealed PASS capture by replacing slots 05–08 after each new SHOT passes its assigned extreme-region check. Bind retained PNGs to the original manifest and check BOOTTIME continuity within each acquisition session. Apply the same fit and holdout gates to the derived set. [Corner supplementation protocol](DAY3C_C01.md#data-and-review)

An upper-corner holdout retry may replace slots 01–02 of a sealed PASS acquisition. Validate the derived eight-view set against the exact fit seal named in the original holdout capture. Preserve the frozen K/D and apply all holdout gates to the derived set. [Holdout supplementation protocol](DAY3C_C01.md#data-and-review)

### ADR-28 Three-axis rotational extrinsics and effective timing

Bind C02 to the accepted C01 validation seal, its distortion model and the matched camera signature. Use two headless native-IMU estimation takes with a new stationary bias per take and a new holdout captured after freezing. Estimate the proper rotation from IMU coordinates to camera coordinates from signed relative motions, with one common support set per take for all offset candidates. Use the effective offset convention `t_camera = t_imu + offset_ns`. Retain the raw frame and IMU ledgers, checkerboard pose tracking and per-offset residuals. Give C03 the sealed intrinsics and accepted C02 calibration after physical review. [Experiment and gates](DAY3C_C02.md)

Bind C02 estimation and holdout to a common exposure profile. The validated 9 ms option preserves automatic analogue gain and records actual per-frame exposure and gain. Retain the original auto-exposure interpretation for historical captures and frozen estimates. [Fixed capture evidence and protocol](DAY3C_C02.md#fixed-9-ms-acquisition-profile)

### ADR-29 Three-axis CPU reference and measured acceptance

C03 uses the existing native-rate quaternion integrator, frame-time interpolation, fixed-lookahead smoother and CPU warp after rectifying the input to the same K. Both comparison views apply the same fixed zoom and use the intersection of all valid regions over the clip. Synthetic tests use analytic noncommuting rotations with known camera geometry and signed offset. The measured entry point requires the pinned C01 seal and an intact C02 PASS validation artifact, with matching capture profile and native IMU provenance. [C03 contract and reproduction](DAY3C_C03.md)

### ADR-30 Pre-encode GLES parity against the fixed C03 reference

C04 checks the C03 CPU source against its audited commit and reads the sealed C03 pose ledger. CPU rectification, clipped ±15-frame smoothing and center crop are shared. The native Day 2 GLES renderer uses the same warp request. Color is scored on common valid pixels, while geometric and final validity masks are scored independently over all pixels. Host llvmpipe verifies the offline path. Pi V3D parity and timing remain unmeasured. [Predeclared numerical limits](DAY3C_C04.md)

### ADR-31 Paced synthetic XYZ headless replay

C05 uses the Phase 3B bounded decoder and hardware encoder with C03's frame-time
quaternions and clipped lookahead window. Release input on the sealed
synthetic video PTS schedule. Apply C04's V3D warp and preserve frame ID and
PTS through hardware H.264 output. Use the full host XYZ seal and accepted
Pi C04 binary provenance as entry gates. Score the actual pre-encode frames
against C03 after the measured window. Use the GPU validity mask directly for
the fully supported rectified fixture and check equality against C04's full
validity calculation on every frame. Accepted physical C02 calibration remains
a prerequisite for measured XYZ. [C05 validation](DAY3C_C05.md)

### ADR-32 Headless XYZ LAN replay

Use one hardware H.264 encoder and the Phase 3B MPEG-TS/UDP transport for
C06. Use a single 960×540 stabilized stream for the C05 comparison and a
two-panel composite for the synchronized RAW/STABILIZED review. A live
encoder tee records the sender reference while the receiver records the
network bytes and observes decoder output. Verify content and PTS in
display order. Keep the Pi admission-to-pipe and laptop decode observations
in their local clock domains. [C06 protocol](DAY3C_C06.md)

### ADR-33 Opt-in experimental live XYZ transport

Use a separate live sender bound to the operator-approved experimental profile, exact accepted C01 signature, and the recorded C02 FAIL status. Share the existing streaming timestamp association, gap segmentation and bounded smoothing with roll. Keep bias and live vectors in native IMU coordinates until applying the supplied R_CI, then rectify and warp with V3D. A matched source ID is encoded in each panel. Existing measured C02 acceptance continues to require independent validation. [Experimental runtime and observation boundaries](EXPERIMENTAL_XYZ.md)

### ADR-34 Standalone native XYZ runtime

Use a separate CMake target and runtime with replay, send and receive commands. Keep the V2 profile's source launcher and C01 digest explicit and retain the legacy deploy entry points. Share the existing native MPU6050 and EGL/GLES implementations. Use OpenCV for replay geometry and rectification, native libcamera for live acquisition, and FFmpeg binaries for video I/O. Use independent bounded capture, pose and render queues with camera/IMU clock contracts and frame lineage. Collect matched replay evidence before attributing performance gains to the port. [Runtime and measurement guide](XYZ_CPP_RUNTIME.md)
