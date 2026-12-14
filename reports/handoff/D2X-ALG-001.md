# D2X-ALG-001 — Expanded synthetic replay and parameter screen

**PASS** on the host and Pi. The fixture constructs independent Euler product matrices and their exact body rate. It injects bias, deterministic Gaussian gyro noise, a proper IMU-to-camera rotation, both signs of clock offsets and irregular intervals. It exercises pure roll/pitch/yaw, noncommuting motion, pan/tilt plus shake at 1/3/5/10 Hz, a sudden 21° transition, missing samples, and two-frame drain. The large motion rendered with intentionally narrow 1.05 zoom exposes up to 1.68% invalid pixels. This uses the same crop on both sides of the comparison. Other product-quality gates and the default Day 1 profile retain their original settings.

In the seven shake scenarios the analytic reconstruction maximum was at most 0.04066°, including 10 Hz and injected noise. The 21° rapid transition stayed within 0.03761°. Missing samples were rejected on the time-gap contract. The two-frame sequence drained both frames. Independent integration tests also check coverage rejection and native padded BGRX input with distinctive channels. The production Pi equivalence gates remain unchanged.

The host screen evaluated 14 configurations: individual lookahead, strength and crop factors around the default, plus two combined shortlist settings. Candidate images were rendered and assessed with paired timestamps and equivalent crop. The Pi shortlist used the actual V3D path at 640×360. Each candidate kept the complete sequence and reported zero maximum invalid area for this particular fixture. These are profile proposals, not changes to the default.

| Candidate | Future frames / strength / zoom | Nominal lookahead | Angular jitter reduction | Same-crop marker reduction | Crop area retained |
| --- | --- | ---: | ---: | ---: | ---: |
| Low Latency | 5 / 0.50 / 1.10 | 166.7 ms | 54.43% | 53.64% | 82.64% |
| Balanced (existing) | 15 / 0.50 / 1.15 | 500 ms | 48.74% | 47.96% | 75.61% |
| Maximum Stability | 30 / 0.75 / 1.20 | 1000 ms | 73.90% | 47.03% | 69.44% |

The maximum-stability candidate provisioned capacity 39 and observed a 31-pose peak. The extra lookahead reduces angular shake most in the combined case, with no monotonic marker improvement. All three preserve the intended yaw slope near −2.70°/s. Case-dependent frequency response is a reason to keep Balanced as the checked default. The rendered timing includes CPU reference work and checking, so it is not an isolated GPU performance sample. Memory is reported as peak pending frame-plane bytes for each candidate.

Reproduce with `PYTHONPATH=src python3 scripts/evaluate_day2x_algorithms.py outputs/fresh-algorithm`. On the Pi add `--library build/day2/libevs_gpu.so` to run the GPU shortlist. Evidence is in `outputs/day2x/algorithm/host-reviewed/algorithm.json` and `outputs/day2x/final-pi/d2x-algorithm/algorithm.json`.
