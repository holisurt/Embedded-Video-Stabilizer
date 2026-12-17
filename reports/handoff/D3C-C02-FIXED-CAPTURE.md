# D3C-C02 fixed 9 ms calibration capture

**SOFTWARE READY — OPERATOR EXPERIMENT REQUIRED.** The next physical step is a fresh estimate A capture. The fixed setting locks exposure at a requested 9000 µs and keeps automatic analogue gain, matching the verified short shutter trial.

## Pi evidence

Strict SSH verification of all 15 payloads passed in `/home/pi/project16-day3/run.EeK4WRp8/outputs/c02-shutter-retry-20261217T183104Z`. The exact SHA-256 of its manifest is `06968142f5c529481fe4592f018edcb73c041a0c5c520a409066b8c6649eaf70` and its temporary Pi deployment revision was `f4674e8b4c8db42c56cea3e50ae1c36bb0ed2ae8`.

| Trial arm | PITCH/YAW detections | Longest miss | Actual PITCH/YAW exposure |
| --- | ---: | ---: | ---: |
| Fixed 9 ms | 240/240 | 0 frames | 8998 µs |
| Auto | 127/240 | 14 frames | 28109–29999 µs |

The fixed arm reported 8998 µs in all 330 frame records, including the initial settling frames. Its motion analogue gain varied from 6.095× to 6.919×. The capture profile carries this evidence seal and revision along with the accepted C01 and native IMU provenance.

## Deploy and capture estimate A

From the committed checkout containing this change, run on the laptop:

```bash
./scripts/deploy_pi_day3.sh pi@10.42.0.2 "$(git rev-parse HEAD)" --c02
ssh -F /dev/null -t -o StrictHostKeyChecking=yes pi@10.42.0.2
```

Change to the new deployment directory printed by deploy. Run on the Pi:

```bash
mkdir -p build/c02
g++ -std=c++17 -O2 -fPIC -shared -pthread native/imu_worker.cpp -o build/c02/libevs_imu.so
export PYTHONPATH=src
c01=/home/pi/project16-day3/run.T2f98nO7/outputs/c01-holdout-corners-20261217T145927Z/validation
run="outputs/c02-fixed-9ms-$(date -u +%Y%m%dT%H%M%SZ)"
python3 -m scripts.day3c_extrinsics capture estimate-a \
  --c01 "$c01" --imu-lib build/c02/libevs_imu.so --exposure-us 9000 \
  --output "$run/estimate-a"
(cd "$run/estimate-a" && sha256sum --strict -c SHA256SUMS)
cat "$run/estimate-a/outcome.json"
```

Keep the C01 iPad target fixed and follow the existing 28-second C02 cues. Hold the rig still for bias and through the first three seconds. Move the full rig during ROLL, PITCH, YAW and COORDINATED_XYZ, then hold still at STOP_MOTION. Use the same flag for estimate B and eventual independent holdout with the same native binary. A fixed-profile frozen fit requires `--exposure-us 9000` on holdout capture. [Cue table and later stages](D3C-C02.md#first-estimation-take)

## Verification and scope

- Fixed exposure is checked against the same inclusive 8000–10000 µs range as the shutter trial. Capture and offline loading verify the actual metadata across all saved frames. A failed range check keeps the sealed exposure and gain ledger.
- Host CLI fixtures exercised all three capture roles through the real camera/IMU capture coordinator with device boundaries mocked. They verified the fixed exposure request reaches CameraSource, measured gain and exposure are preserved, both range endpoints pass, and an out-of-range frame fails.
- The host fit/holdout path rejects mixed A/B profiles, a mismatched holdout capture request and a mismatched sealed holdout. Verified legacy capture and frozen fit reading plus the original continuity diagnostics. C02 continuity, reprojection, three-axis and timing thresholds remain unchanged.
- Offline diagnostic replay of the original sealed Pi A/B pair resolved both profiles to auto, reproduced the recorded failures at A frame 421 and B frame 339, and verified all eight replay artifacts. The fresh replay is in `outputs/c02-fixed-capture-legacy-replay-20261218/` with manifest SHA-256 `84e4288ab818d0e84b93e42446b57c4168bab174c708a5d8c4fab0f7bfdc74a4`. The fit command returned the expected exit 1 on the original continuity failure.
- `PYTHONPATH=src python3 -m unittest tests.integration.test_c02_extrinsics tests.integration.test_c02_shutter tests.unit.test_c02_rotation -v` passed seven tests, exit 0. Full host smoke with the existing native GPU bridge and surfaceless EGL passed 95 unit tests, 39 integration tests, two opt-in skips and SystemC, exit 0.
- No new physical estimate or holdout ran during this implementation. Existing Pi evidence was read only.
