# D0-INIT-001 — Day 0 engineering handoff

Execution date **2026-11-28 ICT (UTC+07:00)**. Project 16, Embedded Video Stabilizer, Embedded Multimedia Systems, HUST, semester 20261.

## Executive summary

Established a reproducible host baseline in the existing private repository. Configuration and package checks, a deterministic 1280×720 image warp and a five-frame C++17/SystemC simulation passed. Hardware-dependent outcomes remain open. The roadmap reserves real acquisition, stabilization and Pi integration for subsequent tasks.

## Repository and environment evidence

- Workspace and Git root matched `/home/duyenhung/Desktop/Embedding System/TermProject`. The initial branch was unborn `main`. Only Git metadata and the session-protected directories were visible. No existing project file or original context file was found.
- `gh auth status` confirmed the active account holisurt when run with network approval. The first restricted attempt exited 1 and reported an API connection failure. The approved retry succeeded without changing authentication. The author and committer resolved to holisurt with an email configured.
- `gh api repos/holisurt/Embedded-Video-Stabilizer --jq '{full_name, private, default_branch}'` exited 0 and returned `{"default_branch":"main","full_name":"holisurt/Embedded-Video-Stabilizer","private":true}`. `git ls-remote --refs origin` exited 0 with no refs before initialization. Both origin URLs resolved to the expected GitHub repository.
- `./scripts/check_host.sh` exited 0 on Ubuntu 26.04.1 LTS x86_64. It measured about 14 GiB RAM and 58 GiB free filesystem storage. It found Python 3.14.4, NumPy 2.3.5, OpenCV 4.10.0, Git 2.53.0, GCC/G++ 15.2.0, CMake 4.2.3, FFmpeg 8.0.1, SystemC 3.0.2 and Codex CLI 0.172.0. Separate version probes found Node 22.22.1 and npm 9.2.0.
- Historical operator evidence is documented in [CONTEXT.md](../../CONTEXT.md). It includes the laptop model, earlier synthetic/OpenCV and SystemC tests, ChatGPT login, GitHub repository setup, Wi-Fi capability, and historical Codex CLI 0.162.1.

## Files and directories created

- Root operating agreement, introduction, context, roadmap, progress, Git ignore, EditorConfig and Python src-layout metadata.
- Python package and nine subpackages, six runtime/calibration files, tests for configuration and host integration, and reserved synthetic fixtures.
- Host inventory, host smoke and guarded Pi inventory scripts, a five-frame example in `model/systemc/` and a reserved `model/uml/` directory.
- `docs/` requirements, architecture, decisions, hardware, testing, development and network documents, plus benchmark guidance, weekly report space and this handoff.
- Project Codex config, four repo-scoped skills, and tracked anchors for private local `data/` and generated `outputs/`.

## Codex, skills and dependencies

The project config sets high reasoning effort, workspace-write, on-request approval and disabled outbound networking in the workspace-write command sandbox. It preserves the operator's model selection. Installed CLI 0.172.0 accepted strict configuration parsing. An app-server running inside the command sandbox initially exited 1 due to its nested Linux sandbox/read-only filesystem constraints. After explicit approval, the local app-server `config/read` reported a project layer with the intended values. The startup output included a warning about deprecated `features.multi_agent` outside the new project file. Project trust, global Codex settings and global skills were left as found. Model support for high reasoning is model-dependent. [Codex settings](https://learn.chatgpt.com/docs/config-file/config-reference)

The local skill catalog included bundled `skill-creator`, `skill-installer` and `openai-docs`, and user skills such as `systematic-debugging` and `verification-before-completion`. The new instruction-only skills are `evs-hardware-validation`, `evs-algorithm-validation`, `evs-performance-benchmark` and `evs-task-handoff`. The bundled `quick_validate.py` passed for all four, and app-server `skills/list` discovered all four from this repo. Shared configuration and skill discovery behavior are described in [development](../../docs/DEVELOPMENT.md).

No external skill or plugin was needed. The existing GitHub CLI covers the Day 0 Git operations and the project has no CI workflow. No packages were installed. Smoke testing reused installed Python, NumPy, OpenCV, G++, pkg-config and SystemC. Installed CMake and FFmpeg were inventoried. Pi dependencies await on-device validation.

## Tests and evidence

| Command or check | Result | Observation |
| --- | --- | --- |
| `./scripts/check_host.sh` | PASS, 0 | All 13 probes reported PASS. Codex reported a read-only alias warning and printed its version. |
| `./scripts/smoke_test_host.sh` | PASS, 0 | Six unit tests and two host integration tests succeeded. The 1280×720 synthetic identity warp and known translation passed exact pixel checks. |
| `pkg-config --cflags --libs systemc`, C++17 compile and simulation through the smoke script | PASS, 0 | Linked with `-lsystemc`; five events, 33.333 ms apart. |
| Python tomllib on config, package and project Codex files | PASS, 0 | Parsed seven TOML files. |
| Bundled skill validator and app-server list/config queries | PASS, 0 | Four valid/discoverable skill IDs and all requested project settings. |
| Read-only `iw` queries on both known adapters | PASS, 0 | `wlp6s0 AP supported`, `wlxccbabdb46ec4 AP not advertised`. Restricted first attempt could not access generic netlink. |
| `./scripts/check_pi.sh` on laptop | SKIPPED, 0 | `SKIPPED Pi inventory (no readable device-tree board model)`. |
| Pi power, boot, SSH, camera, IMU, calibration, EGL/GLES, hardware encoding and sustained pipeline | BLOCKED | Requires verified power, devices, setup and subsequent implementation. |
| Local demo network | UNVERIFIED | Only AP capability was probed. |

Simulation stdout (simulated time had no connection to capture performance):

```text
frame=1 sim_ms=33.333
frame=2 sim_ms=66.666
frame=3 sim_ms=99.999
frame=4 sim_ms=133.332
frame=5 sim_ms=166.665
```

The [test matrix](../../docs/TESTING.md) records pending algorithm and end-to-end checks. The staged review covered 51 UTF-8 files. `git diff --cached --check` and the staged scan passed. The scan checked Git file modes, working-file consistency, common credential patterns, binary content and a 100 KB per-file ceiling. Dataset, generated output, private configuration and session examples matched the ignore rules. Run `git status --short --branch` and `git rev-parse HEAD` to recover the Git state. The terminal handoff records the resulting commit and remote verification.

## Decisions, assumptions and unresolved questions

- Use an offline-first rotation-only design with a world-to-camera quaternion, explicitly signed clock mapping, bounded queues and preserved raw measurement data. Day 0 also sets a proposed queue capacity of 24, strength 0.5 and black invalid regions. These choices await algorithm and device tests.
- Treat 720p30, 15 future frames, crop zoom 1.15 and 4 Mbps as provisional settings. The lookahead alone adds about 500 ms at 30 FPS. Check latency and crop during integration. Establish a renderer and validate hardware encoding from processed frames separately from direct camera recording.
- The actual Pi revision, RAM, boot, SSH endpoint, camera modes, sensor timing and IMU breakout are unknown. Confirm a suitable 5.1 V / 3 A supply before load testing. Wires, Ethernet cable, rigid mount and chessboard are missing or unconfirmed. IMU purchase and selection need operator review.
- The original assignment PDF was not available to verify. Maintain UML and SystemC as required working deliverables. The SystemC example establishes toolchain functionality.
- Review the assumed timing policy, rotation sign/order, edge draining and comparison tolerances during Day 1. Pi metadata, achievable IMU rates, EGL compatibility and processed-frame encoding remain technical risks.

## Next proposed task

Implement deterministic replay and Day 1 timing/orientation tests for both offset signs, clock metadata, known-axis integration and quaternion continuity. In parallel, the operator can verify power, OS boot and the actual network endpoint before camera/IMU bring-up.

## English academic progress points

- Established a private repository baseline with modular Python packaging, reproducible configuration profiles, test procedures and traceable requirements.
- Verified synthetic OpenCV warping at 1280×720 and simulated five camera frame events at 33.333 ms intervals using C++17/SystemC.
- Documented camera–IMU timestamp and rotation conventions and the planned validation procedure for EGL/OpenGL ES and hardware H.264 encoding of processed frames.
- Confirmed laptop AP capability. Raspberry Pi power, boot, device connectivity, camera/IMU acquisition and embedded performance remain pending.
