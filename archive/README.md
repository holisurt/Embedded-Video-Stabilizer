# Experiment archive

Run archived commands from the repository root. The [C++ XYZ runtime](../docs/XYZ_CPP_RUNTIME.md), [Python XYZ demo](../docs/EXPERIMENTAL_XYZ.md), [hybrid runtime](../docs/DAY2_RUNTIME.md) and [roll-only demo](../docs/DAY3B_LIVE.md) have their own entry points.

| Old path | Current path | Reason and checked references |
| --- | --- | --- |
| `docs/DAY2X.md` | [pre-rig-performance/README.md](pre-rig-performance/README.md) | Reproduction for PBO and encoder A/B tests, endurance runs and evidence packaging. Updated testing and closeout links. |
| `scripts/experiment_pi_day2x.sh` | `archive/pre-rig-performance/experiment_pi_day2x.sh` | Drives explicit PBO and I420 variants. Only the experiment runbook and optimization handoff call it. The native CMake experiment option remains available. |
| `scripts/probe_day2x_readback.py` | `archive/pre-rig-performance/probe_day2x_readback.py` | Imported the shared GPU bridge and was invoked by the A/B shell runner. Updated that invocation. |
| `scripts/reliability_pi_day2x.py` | `archive/pre-rig-performance/reliability_pi_day2x.py` | Pi endurance and watchdog CLI. Calls the hybrid runtime. Updated its two runbooks, closeouts and watchdog tests. |
| Two watchdog tests in `tests/unit/test_hardening.py` | `archive/pre-rig-performance/test_watchdog.py` | Exercises only the endurance script and synthetic CPU/VM counter fixture. Host smoke and hybrid Pi deploy still run these tests. Encoder, replay, IMU and frame-boundary tests stay in the normal suite. |
| `scripts/package_day2x_evidence.py` | `archive/pre-rig-performance/package_day2x_evidence.py` | Packages allowlisted historical evidence. Updated the runbook and repository-relative root calculation. |
| `scripts/benchmark_pi_imu_timing.sh` | `archive/imu-timing/benchmark_pi_imu_timing.sh` | Diagnostic acquisition matrix calls hybrid capture with explicit instrumentation. Updated the timing closeout and script root. |
| `scripts/audit_imu_gaps.py` | `archive/imu-timing/audit_imu_gaps.py` | Historical hybrid ledger analysis. Timing closeout is its only caller. The separate `embedded_video_stabilizer.imu_audit` module is still used by roll diagnostic recipes. |
| `scripts/summarize_pi_imu_timing.py` | `archive/imu-timing/summarize_pi_imu_timing.py` | Summarizes the matrix. Updated the timing closeout. |
| `scripts/summarize_day2x_imu.py` | `archive/imu-timing/summarize_day2x_imu.py` | Reads the original stationary bias and drift experiment layout. Checked repository callers and retained original input paths. |
| `scripts/package_imu_timing_evidence.py` | `archive/imu-timing/package_imu_timing_evidence.py` | Packs the original timing matrix and analysis logs. Updated the repository-relative root. The package still resolves its historical handoff. |
| `scripts/benchmark_preview_pipe.py` | `archive/preview-pipe/benchmark_preview_pipe.py` | Standalone host comparison against the Git-pinned HDMI pipe. Updated the HDMI handoff command. The preview pipe and its unit tests remain part of roll live. |

The archive dependencies run toward shared production libraries. The caller review covered Python imports and module entry points, shell subprocesses, CMake targets and shader embedding, Git archive deploy lists, test discovery, generated fixtures, tracked manifests and Markdown commands. The base had no tracked CI workflows. The hybrid deploy includes the performance and timing directories so its documented Pi experiment recipes remain usable. Captures, video, log and checksum locations in historical reports identify the recorded runs. [Release deployment evidence](../reports/evidence/project16-demo/README.md)

The analytic replay helper and its tests remain in `scripts/evaluate_day2x_algorithms.py` and `tests/integration/test_algorithm_cases.py` for clock offset, gap and crop coverage. The C03–C06 chain remains in place because the Python XYZ rollout and C++ comparison harness share its components. The C++ jump investigation, segment fixture and parity harness remain together in `tests/xyz/`. Freeze/holdout diagnostics and their deployment helpers remain with calibration. Further packaging changes for `native_live`, `native_timing` or `native_screening` would require a roll diagnostics and preview continuation replay. [Cleanup verification](../reports/handoff/CPP-XYZ-CLEANUP.md)
