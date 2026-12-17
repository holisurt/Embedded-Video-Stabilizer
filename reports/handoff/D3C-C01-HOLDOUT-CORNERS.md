# D3C-C01 holdout upper-corner supplementation

The operator reported a C01 holdout failure confined to the top-left and top-right extreme regions, with 24/24 grid cells, 0.27485 px RMS and both lower regions occupied. The Pi bundles were unavailable on the host. Physical supplementation and revalidation are UNVERIFIED.

## Deploy from the laptop

From the repository root, package the C01 scripts in a temporary deployment commit. The working branch stays intact.

```bash
(
  set -eu
  deploy_checkout=$(mktemp -d /tmp/project16-c01-deploy.XXXXXX)
  git clone --quiet --no-hardlinks . "$deploy_checkout"
  cp scripts/day3c_intrinsics.py scripts/c01_model.py "$deploy_checkout/scripts/"
  git -C "$deploy_checkout" add scripts/day3c_intrinsics.py scripts/c01_model.py
  if ! git -C "$deploy_checkout" diff --cached --quiet; then
    git -C "$deploy_checkout" -c user.name='Project 16 deploy' -c user.email='deploy@localhost' \
      commit -qm 'Add C01 holdout corner supplementation'
  fi
  "$deploy_checkout/scripts/deploy_pi_day3.sh" pi@10.42.0.2 HEAD --c01
)
ssh -F /dev/null -t -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:8765:127.0.0.1:8765 pi@10.42.0.2
```

## Capture and validate on the Pi

Change to the deployment directory printed by the script and keep the physical target, focus and 0° mount from the original holdout.

```bash
export PYTHONPATH=src
original_run="$HOME/project16-day3/run.HjXdhSj0/outputs/c01-corners-20261217T143517Z"
run="outputs/c01-holdout-corners-$(date -u +%Y%m%dT%H%M%SZ)"

python3 -m scripts.day3c_intrinsics supplement-corners --role holdout \
  --source "$original_run/holdout-capture" --frozen "$original_run/frozen" \
  --preview-port 8765 --output "$run/holdout-capture"
```

Enter READY after the seal checks. Once preview is listening, open `http://127.0.0.1:8765/`. For pose 01 move one inner corner into the top-left green region, then enter SHOT. For pose 02 use the top-right region. Each SHOT must detect all 54 corners and reach its assigned region. Keep the whole checkerboard and its white border in frame. Retry an unsuccessful shot within the three-attempt limit. Reuse the original sealed source with a fresh output directory if the session fails.

After the capture passes, verify its manifest and validate all eight poses.

```bash
(cd "$run/holdout-capture" && sha256sum --strict -c SHA256SUMS) &&
python3 -m scripts.day3c_intrinsics validate \
  --capture "$run/holdout-capture" --frozen "$original_run/frozen" --output "$run/validation"
cat "$run/validation/outcome.json"
(cd "$run/validation" && sha256sum --strict -c SHA256SUMS)
```

Review `holdout-capture/provenance.json` for the six retained files, two replacements, both sessions and the original frozen seal. Review `validation/metrics.json` for the four coverage flags, reprojection errors, pose diversity and both minimum registration distances. The sealed validation publishes `intrinsics.json` on PASS with the same K/D.

## Host verification

On branch `development/day3c-three-axis`, based on `8b47b08` with the fit supplementation changes in the working tree, the synthetic test reproduced a holdout failure confined to the two upper corners and passed revalidation after two replacement poses. It rejected a different fit seal before READY, rejected incomplete detection and wrong-region SHOTs, kept poses 03–08 byte-identical through a simulated reboot and preserved the K/D and frozen seal. A synthetic replacement that reached the intended region but was too close to a fit view failed the existing pose-separation gate.

| Command | Result |
| --- | --- |
| `PYTHONPATH=src python3 -m unittest tests.unit.test_c01_model tests.integration.test_c01_intrinsics -v` | PASS, exit 0. Five passing tests and one opt-in loopback skip. |
| `EVS_NATIVE_LIBRARY="$PWD/build/b04-fix-host/libevs_gpu.so" EGL_PLATFORM=surfaceless ./scripts/smoke_test_host.sh` | PASS, exit 0. 92 unit tests, 35 passing integration tests, two opt-in skips and five SystemC events. |
| Temporary deployment commit, C01 archive listing and `supplement-corners --help` | PASS, exit 0. The archive contains all three C01 runtime scripts and exposes the holdout CLI options. |
