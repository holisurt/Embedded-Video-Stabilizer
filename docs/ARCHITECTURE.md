# Architecture and data contracts

```mermaid
flowchart LR
    Camera[CameraSource] --> Align
    IMU[ImuSource] --> Align[Clock alignment and interpolation]
    Camera --> Recorder[Raw video and metadata recorder]
    IMU --> Recorder
    Recorder --> Replay[Offline replay]
    Replay --> Align
    Cal[Synthetic or measured calibration] --> Align
    Cal --> Pose
    Align --> Pose[Bias correction and quaternion integration]
    Pose --> Smooth[Bounded trajectory smoothing]
    Smooth --> Warp[Homography crop and warp]
    Cal --> Warp
    Warp --> Encode[Pixel conversion and hardware H.264]
    Encode --> Mux[Container muxing]
    Mux --> Eval[Comparison and metrics]
    Recorder --> Eval
```

| Layer | Responsibilities and proposed Python interfaces |
| --- | --- |
| Sensor | `CameraSource.frames()` yields frame buffer, ID and original camera timing/exposure metadata. `ImuSource.samples()` yields raw sample ID, angular velocity and timing metadata. Both can feed a loss-accounted dataset recorder. Replay preserves the recorded domains and values. |
| Processing | Synchronize clocks before time interpolation. Correct gyro bias, rotate into camera axes, integrate pose, smooth the trajectory, plan crop and build the homography. Give the same geometric request to the OpenCV reference and the EGL/GLES backend. |
| Output | Convert processed frames to the encoder-supported pixel format; give the V4L2 M2M encoder ownership for its buffer lifetime, then mux the bitstream. Metrics, raw/stabilized comparison and optional controls subscribe outside the critical path. |

Sensor and hardware output interfaces are proposals. The implemented offline interfaces follow below. Keep host-only runs independent of hardware packages. Pi modules can import Picamera2/libcamera and backend libraries when their modes are selected. EGL must produce a verified OpenGL ES context and hardware renderer. Identify encoder node and driver plus queue format/capabilities before claiming hardware H.264. A camera-to-H.264 test covers the direct capture path only. Test processed frames by checking marker/warp changes after decoding and preserving evidence of their route through the selected hardware device.

## Geometry and quaternion conventions

- Camera axes follow OpenCV. +x points right, +y down, +z forward. Column vectors and right-handed active rotation matrices are used. A matrix labeled `R_ab` maps coordinates from b to a. `R_ci` maps IMU vectors into camera coordinates.
- Record gyro angular velocity in rad/s. Subtract the gyro bias in IMU coordinates, then compute `omega_c = R_ci @ (omega_i - bias_i)`. Use integer nanoseconds for recorded time and convert the centered interval to seconds for integration.
- Store scalar-first unit Hamilton quaternions `(w, x, y, z)`. `q` represents world-to-camera `R`, so camera-frame body rate over an interval updates `q_next = delta_q(-omega_c * dt) ⊗ q`. Here `delta_q` is the unit exponential rotation with half-angle components, and the product is left multiplication. Normalize each step and choose `q_next` or its negation so its dot product with the previous stored quaternion is nonnegative. Check this sign and order on known-angle and noncommuting-axis cases before using real data.
- Let `R_s` be the smoothed world-to-camera rotation. In a shared rectified camera pixel plane, `H = K @ R_s @ R.T @ inverse(K)` maps measured to stabilized homogeneous coordinates. Dehomogenize after transformation. GPU sampling maps output to input with the inverse of the forward crop/warp transform. Define texture origin, texel centers and RGB/YUV conversions explicitly and test against OpenCV.
- Keep lens distortion handling explicit at the coordinate boundary. Decide whether to rectify first or compose distortion into inverse sampling before applying this model to distorted input. Apply the zoom about the chosen output center and mark samples that fall outside source bounds as black. Expose invalid area to evaluation. Define how smoothing drains the final lookahead window and how tracking handles gaps before using live video.

## Clocks and dataset

Keep each original integer-nanosecond sensor timestamp and its actual clock source. Record nearby host acquisition time and the host clock domain (monotonic or boottime as appropriate), plus exposure duration. Record IMU acquisition time separately from host FIFO read time even when only FIFO read timing is initially available. Describe reconstructed timing and uncertainty. Verify whether the actual camera timestamp identifies exposure start, frame start or another event and document how exposure or row timing affects the comparison.

Map gyro times to the camera reference clock before interpolation. With drift terms initially disabled, use `t_in_camera = t_imu + imu_to_camera_offset_ns` after bringing times onto comparable clock scales and origins. Positive offset puts the sample later numerically on the camera time axis. The synthetic pair `100 ns → 120 ns` implies `+20 ns`; test both signs in Day 1. Retain clock origins and raw times so a future affine drift fit can be anchored at reference times. Interpolation must reject unsupported gaps and avoid extrapolation unless an explicit policy is reviewed.

```text
data/<session_id>/
    raw.mp4
    frames.csv
    imu.csv
    calibration.json
    metadata.json
```

- `frames.csv` minimum fields are `frame_id,sensor_timestamp_ns,exposure_us`. Add `sensor_clock,host_timestamp_ns,host_clock,status`, and retain mapping from frame ID to container PTS and any capture sequence gaps.
- `imu.csv` minimum fields are `sample_id,timestamp_ns,gx_rad_s,gy_rad_s,gz_rad_s`. Add `sensor_clock,host_read_timestamp_ns,host_clock,timestamp_quality,loss_count` as applicable. Record original sensor units/register counts when available and store derived values separately.
- `calibration.json` stores resolution, intrinsics `K`, distortion `D`, `R_ci`, bias vector `gyro_bias_rad_s`, signed `imu_to_camera_offset_ns`, and optional `rolling_shutter_readout_ns`. The example is unset. Synthetic files and measured calibration have distinct status. Real calibration needs provenance and a rig/session association in metadata. Validate physical matrix properties and calibration residuals during the calibration task.
- `metadata.json` records schema version, session ID, device IDs, active profiles, raw timing semantics, loss counters, tool/Git versions and calibration provenance. Preserve raw measurements and write derived data to outputs or a separate dataset subpath.

## Bounded work and ownership

The provisional frame-queue capacity is 24 and must exceed lookahead. At 30 FPS, 15 future frames add roughly 500 ms before processing and encoding. Queue overflow defaults to dropping the newest frame and logging frame ID and stage loss. Synthetic mode aborts on overflow. Preserve observability even when a buffer is lost. Pass a single owner or explicitly retained reference through each stage and release it after consumer completion. Account for buffers held by the camera driver, processing, and encoder in addition to the application queue. Bound and audit each queue when implementing the pipeline. Start with explicit copies when needed to establish correctness and leave DMA-BUF work for later.

## Day 1 timing and orientation interfaces

`sync.ClockDomain` describes the scale, epoch, preserved integer reference, timestamp event and quality. A signed constant `ClockAlignment` requires comparable scale and epoch. Relative video PTS or mixed MONOTONIC/BOOTTIME inputs require a separate verified conversion. The grid offset estimator uses a common camera-time overlap and correlation on matched scalar motion signatures. Low motion, weak matches, competing peaks and edge optima fail. Drift fitting is disabled.

`sync.FrameTimestamp` and `imu.GyroSample` retain sequence ID and status. The sequence validators require consecutive IDs starting at zero, OK status and strictly increasing integer timestamps within explicit gap bounds. `imu.GyroBias` retains provenance. Estimate bias by averaging a known stationary interval with an explicit per-axis noise ceiling. Integrate the average of the two endpoint rates over each native IMU interval using the quaternion exponential. The initial pose belongs to the first IMU sample. The first/last covered times are inclusive. SLERP uses shortest-path interpolation between already integrated orientations. There is no extrapolation or bridging of invalid intervals. The midpoint-rate policy is exact for constant body rate and approximates changing noncommuting rates at native sample cadence.

## Day 1 smoothing and warp

`calibration.Calibration` validates pinhole intrinsics, proper extrinsics, distortion, signed offset and provenance. The legacy measured guard returns its original dictionary after validation. Version 1 files can omit the distortion model tag. The existing coefficient vector then selects the rectified (all-zero) or OpenCV model. Offline warping requires rectified images and the matching rectified K. A distorted input must be rectified upstream.

`stab.smoothing.OrientationSmoother` emits each frame once using up to 15 past poses, the current pose and 15 future poses. Align quaternion signs to the current pose, average the components, normalize, and SLERP from current to average at strength 0.5. Clip the window to available poses at startup and drain the shortened window at EOF. Only pending frames need raw pixel buffers. The default capacity is 24 with synchronous processing holding at most 16 pending frames including the current one, plus 15 past quaternions. Lookahead adds about 500 ms at 30 FPS in a live pipeline.

`stab.warp.WarpRequest` carries the shared forward homography after centered crop zoom. The integer coordinates denote pixel centers and the crop center is `((width-1)/2, (height-1)/2)`. The CPU backend explicitly supplies the inverse to OpenCV, uses bilinear sampling and emits a boolean valid mask. Source coordinates outside the closed pixel-center bounds or non-finite coordinates produce black, with 1e-9 pixels of boundary roundoff allowance. Day 2 can use the request's inverse and match the same sampling and border semantics.

## Offline executable path

`recording.load_replay` validates the version 1 recording and calibration, checks a declared same-motion clock mapping, and requires explicit frame and IMU gap limits. Frame records include a CFR `container_pts_ns` relative to the MP4 start in addition to the absolute sensor timestamp. `decode_video` checks decoded presentation time within 1 µs of that CFR mapping using the FFmpeg backend. Version 1 expects consecutive zero-based IDs, zero declared losses, rectified geometry and explicit clock descriptors including scale, epoch, reference, event and quality. A measured replay needs its own measured session-associated calibration and synchronized clocks. No real fixture accompanies Day 1.

`offline.stabilize` validates and integrates the gyro trajectory, resamples it at the frame timestamps, then decodes and smooths using a bounded pixel queue. Gyro data and pose metadata are loaded into memory for offline diagnostics. Each emitted frame has the original frame ID, absolute timestamp and CFR PTS in `orientations.csv`. Input and output failures abort the new directory before publication when the writer or lineage check raises an error. The separate evaluation command decodes both results, validates lineage and counts and enforces the synthetic thresholds. Output uses OpenCV/FFmpeg software MPEG-4 Part 2 (`mp4v`). The Pi H.264 backend remains a separate project task.

## Day 2 pre-rig hybrid path

Python retains configuration, Picamera2 and MPU6050 acquisition, clock metadata, Day 1 pose integration and smoothing, homography, output orchestration and evaluation. C++17 owns one thread-affine EGL/GLES3 context, textures, shaders and framebuffer through the C ABI in `native/warp.h`. A synchronous ctypes call borrows source and destination buffers with explicit pixel format, length, stride, frame ID and row-major inverse geometry. GLSL applies the inverse in pixel-center coordinates. Both texture upload and framebuffer readback treat memory row zero as the logical top row. GLes samples BGRX as byte-preserving RGBA, writes BGR in the same order and uses alpha as the valid mask. GL_LINEAR sampling, center crop in the request and literal zero outside valid bounds match the Day 1 geometric contract within the documented tolerance.

Picamera2's callback copies the mapped visible BGRX plane before releasing the camera request. It places the independent buffer in a bounded 24-frame queue and writes each observed frame outcome, including drop-newest. The poll-based IMU owns an independent I2C thread and bounded 1024-observation queue, with raw counts and per-observation timestamps. Camera and IMU clocks are recorded even when the modes perform no motion alignment. Synthetic replay uses the Day 1 signed clock map and dataset calibration. A persistent CPU decoder can prefetch up to seven BGRX frames, with one decode/conversion in flight and up to 16 pending pixel planes for lookahead. This partitions the provisioned capacity of 24 without changing the 15 future frames. Decode and input conversion durations are measured separately.

The buffer-copy path is camera DMA plane → CPU-owned BGRX plane → GLES texture → reusable BGRA readback → I420 conversion → bounded OS pipe → persistent FFmpeg V4L2 M2M. The encoder reports aggregate FFmpeg progress approximately every 0.5 seconds with CLOCK_BOOTTIME observations. It does not expose individual hardware frame completion to Python in this implementation. Its logs identify the device/driver, and FFprobe plus strict FFmpeg decode verify the completed stream and frame count. CFR video PTS is assigned by output index. Original camera timestamps and drops remain in the separate CSV. Native upload/draw timings measure CPU submission. Readback synchronizes outstanding work and can include prior GPU execution. Live host transport is measured from Picamera2 callback observation to submission completion on CLOCK_BOOTTIME.

Day 2+ keeps direct client readback. I420 conversion defaults to OpenCV. Explicitly selecting `EVS_I420_BACKEND=libyuv` uses the installed native `ARGBToI420` function on the same BGRX/BGRA byte layout and rejects an unavailable library. The same packed I420 planes enter the H.264 pipe. Live recording streams IMU rows to CSV and assesses timing afterwards from the two timestamp columns and the drop count. This avoids retaining parsed row objects while verifying the encoded video. Timestamp statistics still need memory proportional to the number of active samples. FFprobe verifies stream geometry and nominal CFR metadata after recording. A single strict passthrough decode verifies errors and obtains the actual frame count from FFmpeg's final progress block.

Day 2++ gives one writer thread ownership of the IMU CSV. The capture thread prepares fixed batches of 16 observations and publishes to a queue of 64 batches. It never waits for the file writer during capture. A full queue or writer error fails the diagnostic explicitly. Order and final partial batches are preserved. The live report reconciles the completed CSV's IDs, row count and queue-drop count against capture counters. `EVS_IMU_TIMING=1` enables additional poll, clock, scheduling and GC observations. The live report keeps video transport and the IMU continuity target separate. Measured replay rejects intervals of 10 ms or more before producing output, even if a dataset declares a larger limit. These observations cannot recover angular motion between samples or establish physical camera/IMU alignment.

## Phase 3B experimental streaming roll

The experimental roll stream accepts camera and IMU arrivals independently on one consumer thread. It retains at most 24 camera frames and 192 native-rate poses. It uses the frozen Phase 3A provisional axis, signed time shift and centered optical-axis warp. Each valid IMU segment starts from identity and owns its own smoothing support. The sink receives an explicit frame outcome and only stabilized outcomes carry a warp request. Recorded GPU replay passes those requests to the persistent Day 2 native bridge and requires V3D on the Pi. The separate production calibration contract continues to govern calibrated live modes. [Protocol and operator gates](DAY3B.md)

B04 binds the live input to the accepted sealed fit and requires fresh stationary bias. A Picamera2 callback owns the capture copy, the I2C worker owns polling and the main consumer owns `RollStream` and EGL. The output contract borrows processed BGRA until the next native call and provides the matching raw frame reference and source timestamps. Producer drops, unsupported poses and failed GPU calls have distinct evidence. Software timing spans include lookahead, capture-to-completion and synchronized native warp timing. [Live experiment protocol](DAY3B_LIVE.md)
