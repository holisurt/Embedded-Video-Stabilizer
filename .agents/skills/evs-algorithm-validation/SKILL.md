---
name: evs-algorithm-validation
description: Validate Project 16 quaternion, synchronization, homography, smoothing, crop, and CPU/GPU numerical behavior using deterministic fixtures and comparable outputs.
---

# Validate stabilization algorithms

Use for numerical changes and offline regressions. Use hardware validation for device bring-up and performance benchmarking for sustained measurements. Begin with the assigned acceptance criteria, the clock and rotation conventions in docs/ARCHITECTURE.md, and a labeled fixture.

1. Generate deterministic gyro samples in rad/s with integer-nanosecond timestamps. Check identity, known-angle and noncommuting rotations, axis directions, normalization and quaternion sign continuity.
2. Inject a known positive and negative timestamp offset, plus gaps and out-of-order samples. Check offset sign, interpolation bounds and timing errors.
3. Use synthetic landmarks to verify raw-to-stabilized homography and inverse sampling. Test identity and directional transforms, pixel-coordinate conventions, crop and invalid regions. If a verified GPU backend is available, compare against the CPU result within a recorded tolerance.
4. Test smoothing at startup and end of stream, with missing frames and invalid inputs. Flag numerical instability and log any deterministic seed.

Return the fixture, commands, expected and observed results and status. Keep synthetic calibration and measurements labeled. Done means tests cover the affected conventions and failure paths, or identify a missing fixture or backend.
