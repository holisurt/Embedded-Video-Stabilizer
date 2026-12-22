# Pi 4 latency optimization: experiment source publication

2026-12-22 (ICT). **PASS — source archive preparation; UNVERIFIED — fresh device execution.**

Added the benchmark scripts and verifiers under [benchmarks/pi4_latency/](../../benchmarks/pi4_latency/).
The archive covers 19 accessible experiment families (EXP04C through EXP05C3C1, with the gaps and historical patch caveats documented in its index).
The source files are kept separate from the production native runtime and earlier releases. No input recordings, calibration payloads, raw masks, H.264, results or SDKs are tracked.

The latest experiment, EXP05C3C1, profiles the unchanged CPU2/direct reference at 540p and synthetic 720p. No new Pi execution or results were obtained in this publication. Earlier source archives with known historical issues are retained and labeled, not silently presented as verified amended Pi versions. Source-only retrieval of the missing Pi-local probes and amended patches is a follow-up if the operator needs complete archive coverage.

Validation: Bash syntax checks, Python source parsing, archive member validation, and inspection for accidental credential/data files. The original C3C1 offline synthetic CSV decomposition test passed (including malformed-timestamp rejection). No Pi build, sensor acquisition, camera calibration, or hardware encode was performed here.

Operator command: see the [benchmark index](../../benchmarks/pi4_latency/README.md#run-the-current-profiling-test-on-the-existing-pi).
