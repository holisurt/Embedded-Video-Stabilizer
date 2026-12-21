# Pre-rig performance and endurance experiments

Run the commands from the repository root. The hybrid runtime and its normal verification are in [Hybrid runtime and deployment](../../docs/DAY2_RUNTIME.md).

The Day 2 defaults and calibration boundary are preserved. Pi diagnostic and replay use a compiled native C++17/GLES backend and the verified H.264 device. The retained performance option is explicit libyuv I420 conversion against the Pi's installed `libyuv.so.0`. OpenCV remains the default. Direct client readback remains the release path. PBO modes are available through a separate experiment build.

## Host regression and evidence

```bash
cmake -S native -B build/day2 -DCMAKE_BUILD_TYPE=Release -DEVS_TEST_SHADER_FAILURE=ON
cmake --build build/day2 -j2
ctest --test-dir build/day2 --output-on-failure
EVS_NATIVE_LIBRARY=build/day2/libevs_gpu.so ./scripts/smoke_test_host.sh
./scripts/reproduce_day1.sh fresh-regression
PYTHONPATH=src python3 scripts/evaluate_day2x_algorithms.py outputs/fresh-sweep
PYTHONPATH=src python3 -m unittest discover -v -s archive/pre-rig-performance
python3 archive/pre-rig-performance/package_day2x_evidence.py outputs/fresh-audit.tar.gz
```

Use `-DEVS_SANITIZE=ON` in a separate Debug build. LeakSanitizer may fail under a process-tracing sandbox before checking allocations. Use a permitted environment for full leak checking and preserve the result of each attempt. The archive script only traverses allowlisted evidence locations and includes a per-member SHA-256 manifest.

## Pi validation

```bash
./scripts/deploy_pi_day2.sh pi@raspberrypi.local --local-sdk
# On the Pi in the printed deployment directory:
export PYTHONPATH="$PWD/src"
export EVS_I420_BACKEND=libyuv
PYTHONPATH=src python3 scripts/evaluate_day2x_algorithms.py outputs/analytic-360 --library build/day2/libevs_gpu.so
python3 archive/pre-rig-performance/reliability_pi_day2x.py cycles outputs/restart-test
python3 archive/pre-rig-performance/reliability_pi_day2x.py sustain outputs/soak-720 --seconds 900
./scripts/benchmark_pi_day2.sh comparison-30 30
```

The watchdog monitors beginning and current thermal flags, newly latched bits, temperature, reserve space and Python/child RSS at five-second intervals. The project stop threshold is 75 °C. It sends SIGINT to the workload and escalates only to its own process group if teardown exceeds the deadline. Keep camera and independent IMU stationary during startup bias checks. A deliberate overload is part of the short suite and expects accounted drop-newest outcomes. Use fresh output paths. The long suite times post-run video verification separately from the capture workload. FFprobe checks stream metadata. The final FFmpeg progress record supplies the count from the strict passthrough decode. The reported live encoder cadence comes from aggregate FFmpeg observations. Per-frame hardware encode completion is unavailable. Physical HDMI is intentionally absent.

To repeat A/B trials, use the reviewed same-source five-second 720p synthetic dataset and `./archive/pre-rig-performance/experiment_pi_day2x.sh <dataset> <fresh-output>`. Thermal, stride, mask, quality and codec checks apply to any candidate. With the separate `EVS_PBO_EXPERIMENT` build, `archive/pre-rig-performance/probe_day2x_readback.py` can test a bounded FIFO ring. The optional `--timer-only` probe uses TIME_ELAPSED_EXT around a draw, separates client readback and discards unavailable or disjoint results. [Khronos query specification](https://registry.khronos.org/OpenGL/extensions/EXT/EXT_disjoint_timer_query.txt)

Day 2+ retains separate physical devices. Real extrinsic calibration, motion-based time calibration and handheld stabilization quality remain outside the pre-rig scope.
