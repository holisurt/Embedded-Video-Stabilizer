# Evaluation workload and metrics

Use identical source video and frame IDs for raw, OpenCV feature-based and gyroscope stabilization. Preserve the camera metadata and the frame/output PTS map. Define motion scenarios (static, handheld jitter, intentional pan), run duration, masks, time window, crop policy and acceptance bounds before comparison. Report dropped data, repeats and exclusions. If the feature baseline cannot run, record the reason and report the available pair with the same measurement procedure.

| Metric | Recording and limitations |
| --- | --- |
| Output FPS and drop ratio | Count distinct emitted frames over monotonic elapsed time; count missing IDs against eligible input, by stage. Include duplicates separately. |
| End-to-end latency | Correlate per-frame acquisition and encoded availability in a verified common clock. Report distribution and lookahead separately. Record clock and alignment uncertainty. |
| Stage/GPU timing | CPU stages use monotonic elapsed time. Identify timer query/fence method for GPU and account for asynchronous execution. |
| CPU and peak memory | State utilization denominator and sampling method. Record process and board context because driver/device allocations can sit outside RSS. |
| Residual image motion RMS | Track consistent scene features in a common valid region and report pixel displacement after separating intentional motion as defined by the workload. Include tracking coverage. Blur, moving objects and tracking failure bias the measure. |
| ITF | Average adjacent-frame PSNR with declared colorspace, data range and mask. Report duplicate/identical pairs separately and define how infinite PSNR enters the aggregate. It is sensitive to scene content and freezing. |
| Crop and distortion | Report retained source area as a fraction of original area, invalid area and relevant geometric distortion. Inspect parallax, wobble and lost field of view. |

Archive commands, configuration, workload ID, resolution, FPS, duration, hardware, OS, software/Git versions and measurement method. Report verified GPU renderer, hardware encoder and throttle evidence for each relevant Pi workload. Separate laptop, simulation and Pi measurements. Gyro RMS is a sensor diagnostic. Keep raw logs and test media local and attach sanitized summaries to the report.

## Pi 4 latency experiment source

See the [latency experiment archive](pi4_latency/) for component benchmarks, integration patch tools, verification scripts and replay profiling. These are historical operator recipes, not changes to the default runtime.
