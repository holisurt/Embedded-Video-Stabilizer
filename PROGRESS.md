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

## Pending evidence and blockers

- BLOCKED — Verify suitable 5.1 V / 3 A power and Raspberry Pi OS Lite boot, revision/RAM and real SSH endpoint. Previous addresses belonged to the laptop.
- BLOCKED — Install the available camera with power disconnected and confirm sensor, modes and timestamp metadata. Select and obtain a supported IMU, wiring and mounting accessories, then verify bus and gyro timing.
- BLOCKED — Measured rig calibration, Raspberry Pi OpenGL ES renderer/warp, GPU-processed hardware H.264, sustained recording and actual Pi performance.
- UNVERIFIED — Hotspot/Ethernet demo path and original assignment PDF.
- PLANNED — Synthetic offset and quaternion integration, smoothing, project CPU warp and comparable evaluation.

Next task is the scoped offline synthetic timing/orientation baseline, with Pi power and boot validation proceeding when the operator has suitable power. See [D0-INIT-001](reports/handoff/D0-INIT-001.md) and [roadmap](ROADMAP.md).
