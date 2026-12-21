# Development and handoff workflow

## Dependencies and tests

Use the verified host Python and system packages for Day 0. Runtime settings use Python 3.11+ tomllib. The C++17 model needs a SystemC library built with a compatible ABI and discoverable via pkg-config. Check actual Pi Python and OS package compatibility before installing Picamera2, libcamera or graphics/encoder dependencies. Keep Pi imports lazy.

```bash
./scripts/check_host.sh
./scripts/smoke_test_host.sh
```

The smoke script sets PYTHONPATH to the project's src directory, runs unittest and compiles under ignored outputs/host-smoke. If a venv is needed to reuse distro packages, use `python3 -m venv --system-site-packages .venv` and activate it. Check that `python -c 'import numpy, cv2'` succeeds. Use `python -m pip install --no-deps -e .` inside that venv only if an editable install is needed and setuptools is available. An isolated offline environment may use the `offline` extras instead after confirming wheel compatibility. Choose one provider for cv2 in a given environment.

## Profiles

Load `configs/default.toml` with `embedded_video_stabilizer.config.load_config(defaults, *overlays)`. Overlay in order. `offline.toml` selects a synthetic CPU test profile. For hardware intent, layer `pi4.toml` and the selected `imu-mpu6050.toml`, then a git-ignored `*.local.toml` containing verified settings. Set real values only after checking the actual device. TOML has no null, so unknown settings use the documented string `unset`. Calibration JSON has nulls.

| Section | Controls |
| --- | --- |
| runtime | Mode offline, synthetic or hardware. Positive bounded queue capacity, with drop_newest or abort overflow. |
| camera | Pixel width, height, target FPS as positive integers and format as a string, initially unset. |
| stabilization | rotation_only, fixed_lookahead, integer future frame count, strength from 0.0 to 1.0, zoom at least 1.0 and black invalid-region fill. |
| imu | unset, mpu6050/i2c or icm42688p/spi; rate in Hz. Device path, address and interrupt are strings so logs can preserve their explicit representation. |
| warp | cpu_reference or egl_gles; fallback is disabled. |
| encode | h264, positive integer bitrate in bits/s, backend disabled, host_software or v4l2_m2m. Host software output is a labeled diagnostic only. |
| calibration | Project-root-relative file path (or local explicit path), mandatory measured flag for hardware. |

Loading a profile validates configuration without opening a device. Before any future hardware run, resolve the calibration path and use `load_measured_calibration` with the configured image dimensions. It rejects unmeasured, incomplete or mismatched records. Schema 1 requires provenance with session_id, source and gyro_bias_source, physical matrices and an explicit or coefficient-derived distortion model. CAL verification still needs measured rig evidence and residuals. A private session dataset can hold its own calibration copy.

## Git and Codex

Start by reading AGENTS.md, CONTEXT.md, PROGRESS.md, relevant architecture decisions and the latest handoff. Check `git status --short --branch` and the current commit. Select the applicable project skill. Implement within task scope and record fresh evidence, failures and decisions. Stage named project paths, review `git diff --cached --check` and `git diff --cached`, check for secrets and artifacts, and use a meaningful English commit. Push only when authorized. Keep data, captured media and private device settings local.

Use `$evs-hardware-validation`, `$evs-algorithm-validation`, `$evs-performance-benchmark` or `$evs-task-handoff` as applicable. The local Codex app-server `skills/list` discovered all four on CLI 0.172.0. If skills do not appear in an existing client session, reopen Codex from the repository and recheck the skill picker. The shared `.codex/config.toml` is applied for trusted projects. Review and accept the trust prompt yourself if shown, then start a new session from the project root. The Day 0 app-server `config/read` confirmed effective project settings. [Codex project configuration](https://learn.chatgpt.com/docs/config-file/config-basic) · [Skill discovery](https://learn.chatgpt.com/docs/build-skills)

After context loss, use the task ID, Git state, current test matrix and last handoff to reconstruct what is confirmed and what remains pending. Re-run the smallest relevant verification before relying on a previous result.

## Native GPU library for the hybrid runtime

Use [Day 2 runtime](DAY2_RUNTIME.md) for the CMake build, CTest, strict SSH deployment and resolution matrix. C++ deployment is rebuilt on the Pi from the reviewed archive. SystemC remains an independent host model. For local tests enable the actual EGL bridge with `EVS_NATIVE_LIBRARY=build/day2/libevs_gpu.so`; Pi bridge tests require V3D.
