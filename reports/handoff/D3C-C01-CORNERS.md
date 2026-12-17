# D3C-C01 corner supplementation

The operator reported that the original fit capture passed 20/20 and the original fit failed only the image coverage gate, with all four outer regions false. The original Pi bundle was unavailable on the host. Pi supplementation and the resulting fit are UNVERIFIED.

## Deploy from the laptop

Use the established Pi Ethernet SSH endpoint. The command creates a temporary local deployment commit from the two changed runtime scripts on top of the current repository HEAD, `8b47b08` at implementation. It uses the existing commit-based C01 deploy path and leaves the working branch untouched.

```bash
(
  set -eu
  deploy_checkout=$(mktemp -d /tmp/project16-c01-deploy.XXXXXX)
  git clone --quiet --no-hardlinks . "$deploy_checkout"
  cp scripts/day3c_intrinsics.py scripts/c01_model.py "$deploy_checkout/scripts/"
  git -C "$deploy_checkout" add scripts/day3c_intrinsics.py scripts/c01_model.py
  if ! git -C "$deploy_checkout" diff --cached --quiet; then
    git -C "$deploy_checkout" -c user.name='Project 16 deploy' -c user.email='deploy@localhost' \
      commit -qm 'Add C01 corner supplementation'
  fi
  "$deploy_checkout/scripts/deploy_pi_day3.sh" pi@10.42.0.2 HEAD --c01
)
ssh -F /dev/null -t -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:8765:127.0.0.1:8765 pi@10.42.0.2
```

## Capture and fit on the Pi

Change to the new deployment directory printed by the script. Keep the same physical board presentation, focus and 0° mount as the source capture.

```bash
export PYTHONPATH=src
source_capture=/home/pi/project16-day3/run.W5qgqsv1/outputs/c01-20261217T134307Z/fit-capture
run="outputs/c01-corners-$(date -u +%Y%m%dT%H%M%SZ)"
python3 -m scripts.day3c_intrinsics supplement-corners \
  --source "$source_capture" --preview-port 8765 --output "$run/fit-capture"
```

Enter READY after source verification. Open `http://127.0.0.1:8765/` after the listening message. For pose 05 aim at top left, pose 06 top right, pose 07 bottom left and pose 08 bottom right. Hold the target and enter SHOT. A saved SHOT passes only with 54 detected corners and an inner corner in the assigned extreme region. Follow the retry prompt for a failed shot. Each pose has three attempts. Use a fresh run if capture exhausts its attempts.

```bash
(cd "$run/fit-capture" && sha256sum --strict -c SHA256SUMS) &&
python3 -m scripts.day3c_intrinsics fit \
  --capture "$run/fit-capture" --output "$run/frozen"
cat "$run/frozen/outcome.json"
(cd "$run/frozen" && sha256sum --strict -c SHA256SUMS)
```

Review `fit-capture/provenance.json` for all 20 images and `frozen/metrics.json` for `coverage.outer_corner_regions` and the other C01 gates. A passing fit requires a fresh independent holdout before physical C01 acceptance.

## Verification

| Check | Result |
| --- | --- |
| `PYTHONPATH=src python3 -m unittest tests.unit.test_c01_model tests.integration.test_c01_intrinsics -v` | PASS, exit 0 for five tests, with loopback exercised separately. The synthetic capture passed 20/20 with four missing regions in the original fit. Supplementation rejected a blank image and a 54-corner image in the wrong region, passed after a simulated BOOTTIME reset, kept 16 byte-identical PNGs and produced a passing refit. Hash checks rejected tampering in both source and retained payloads. |
| `EVS_TEST_C01_HTTP=1 PYTHONPATH=src python3 -m unittest tests.integration.test_c01_intrinsics.C01IntrinsicsTest.test_two_live_shots_with_preview_disconnect -v` | PASS, exit 0 with host loopback socket access. |
| `EVS_NATIVE_LIBRARY="$PWD/build/b04-fix-host/libevs_gpu.so" EGL_PLATFORM=surfaceless ./scripts/smoke_test_host.sh` | PASS, exit 0. 92 unit, 35 passing integration, two opt-in skips and five SystemC events. |
| `ctest --test-dir build/b04-fix-host --output-on-failure` | PASS, exit 0. Four native contracts. |
| Local temporary checkout, commit and C01 Git archive | PASS, exit 0. All three C01 runtime scripts were present. SSH deployment was left to the operator. |
