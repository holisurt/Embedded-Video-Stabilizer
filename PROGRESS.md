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
