---
name: evs-performance-benchmark
description: Benchmark the Project 16 host or Pi stabilization pipeline for throughput, latency, processing cost, encoder path, or comparable video quality.
---

# Measure pipeline performance

Use for quantitative measurements of executable paths. Use the hardware skill for initial device recognition and the algorithm skill for synthetic correctness. Inputs are a fixed workload, the device/profile, a scenario duration, and the measurement method in docs/TESTING.md.

1. Record device and OS, configuration, resolution, capture FPS, elapsed duration, input identity, software revisions and recent throttle flags. Record the renderer and hardware encoder evidence for Pi benchmarks.
2. Measure output FPS, drops with denominators, latency using correlated timestamps, per-stage and GPU timings, CPU utilization and peak memory. Identify the stage and timestamp boundaries. Label simulated results and laptop measurements.
3. Compare raw video, feature baseline if available, and gyro stabilization using aligned frames from the same source. Record residual image-motion RMS, ITF, retained crop area, frame freezing and relevant distortion. Treat gyro RMS as a sensor diagnostic.
4. Keep failures and invalid samples visible. State limitations, skip reasons and the proposed or approved acceptance target.

Return a reproducible command, sanitized raw measurement evidence and results by workload. Done means each reported metric is traceable to a measurement method and all attempted runs are accounted for.
