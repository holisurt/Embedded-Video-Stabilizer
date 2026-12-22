# Raspberry Pi 4 latency optimization experiments

This directory archives the **experimental benchmark source, patch tools and verifiers** developed for the Project 16 gyro-based video stabilizer, separately from the production C++ runtime in `native/`. No camera videos, IMU recordings, calibration payloads, build trees, result ledgers, generated maps, binaries or SDK files are included.

The released scripts are historical replay recipes tied to sealed input bundles and preceding successful output directories. A clean repository clone alone is not sufficient to run every experiment. Supply the authorized input bundle and the matching Pi deployment/SDK; keep them outside Git. See [C++ runtime setup](../../docs/XYZ_CPP_RUNTIME.md) and the individual experiment scripts for prerequisite paths and digests. Existing per-experiment run identifiers are retained for provenance; do not substitute a different capture or binary to get a passing gate. Results are created under the operator's local `$HOME/project16-exp/results`, not in this repository.

## Experiment index

| Test | Purpose |
| --- | --- |
| [EXP04C](exp04c/) | DMA-BUF import and GPU rendering component benchmark |
| [EXP04D](exp04d/) | V4L2 hardware encoder input format and throughput test |
| [EXP04E](exp04e/) | GPU-to-encoder DMA-BUF direct versus copy (original AB24 color-diagnostic version) |
| [EXP05A](exp05a/) | Isolated CPU versus GPU rectification |
| [EXP05B](exp05b/) | Isolated two-pass versus fused GPU transforms |
| [EXP05C0](exp05c0/) | Reference native CPU-rectification / GPU-warp replay |
| [EXP05C1](exp05c1/) | Output-boundary DMA-BUF validation |
| [EXP05C1B0](exp05c1b0/) | Event-driven encoder scheduling, direct versus copy, and recovery verifier |
| [EXP05C1B1](exp05c1b1/) | Integrated event-driven hardware encoding |
| [EXP05C1B2A](exp05c1b2a/) | Audit-only scratch CMA framebuffer pixel parity |
| [EXP05C1B2B](exp05c1b2b/) | Direct GPU rendering into actual encoder DMA-BUF and exact valid-pixel count |
| [EXP05C1B3](exp05c1b3/) | Repeatability and injected IMU-gap contract |
| [EXP05C2A](exp05c2a/) | Isolated exact integer GPU rectification |
| [EXP05C2B](exp05c2b/) | Integrated two-pass GPU with direct hardware encoder |
| [EXP05C2C](exp05c2c/) | Paced and unpaced throughput and backlog |
| [EXP05C2D](exp05c2d/) | CPU/GPU two-pass regression on the same IMU-gap fixture |
| [EXP05C3A](exp05c3a/) | RAW ownership transfer instead of full-frame clone |
| [EXP05C3B](exp05c3b/) | Synthetic 720p feasibility and OpenCV rectification thread sweep |
| [EXP05C3C1](exp05c3c1/) | Full per-frame latency decomposition of CPU2 at 540p and synthetic 720p |

## Historical caveats and source coverage

- EXP04E is the original AB24 experiment. Its channel order failed the color gate; the later Pi-local BGR4 follow-up (EXP04E2) is not included because its exact amended source has not been retrieved. Do not describe the AB24 script as the corrected BGR4 implementation.
- EXP05C1B0 retains the original verifier and the later recovery script. The original verifier encountered a NumPy integer JSON serialization exception; use the recovery path for the original data, as applicable, not a fabricated PASS.
- EXP05C2B retains the originally distributed patch. A Pi-local adjustment addressed its duplicate `#include <vector>` anchor before the passing integrated run. The exact amended Pi-local patch has not been retrieved. Do not treat this archived patch as byte-identical to that later run.
- The sources for EXP04A and EXP04B (capability and camera-only mapping probes) are not present in this publication. They need to be retrieved from the original Pi experiment workspace. Earlier Phase 3 and native runtime tests remain in their existing repository locations.
- EXP05C3B uses a resized/re-encoded synthetic 720p fixture, not native camera 720p calibration. EXP05C3C1 is a profiling handoff awaiting operator results. No claim of live 720p real-time acceptance is made.

## Run the current profiling test on the existing Pi

With the C3B successful result tree and sealed inputs intact, copy the full `exp05c3c1/` directory to the Pi. Run the shell entry point:

```bash
cd "$HOME/project16-exp/scripts/exp05c3c1"
bash exp05c3c1.sh
```

Default: three paired repeats per pacing mode, 12 runs. The `C3C1_REPEATS=1` environment setting runs a shorter smoke test. All timings are collected from existing per-frame ledgers after execution. See [EXP05C3C1 README](exp05c3c1/README.md) for timestamp definitions, validation, disk requirements and evidence packaging. The test uses exact C3B binaries, preserves earlier results and creates no full image dumps.

## Measurement and validation scope

The source archive is not a release integration. No hardware test was executed as part of the publication. The latest profiling script was checked for Python and shell syntax and its offline profiling calculation passed a synthetic ledger unit check, including rejection of corrupted timing. Historical input seals, source IDs, masks, decoded checks and thermal results must be assessed using the actual Pi outputs, not inferred from this archive.
