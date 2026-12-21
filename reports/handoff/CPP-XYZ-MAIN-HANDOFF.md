# C++ XYZ handoff for main

The documentation follow-up is based on the reviewed cleanup commit `c103d3c1b02934e10f7796db5c336d7f90840d21`. Its parent is the published paired crop reference `68e71d35a1c60f91697508de061fcdb3f36662fd`. The README describes the current C++ workflow. The runbook specifies UDP 5610/5611 for C++ and 5600/5601 for Python rollback.

## External inputs

| Check | Status | Evidence |
| --- | --- | --- |
| Default HTTPS clone | PASS | Clean anonymous Git environment, credential helper disabled, no prompts. Default checkout selected `main`. |
| C01 TAR from `project16-demo-20261218` | PASS | Independent anonymous curl download returned HTTP 200 and 942,080 bytes. SHA-256 matched the deployment TAR. `tar -xf experimental-xyz-bounded.tar ./c01/validation` exposed the expected manifest. The pinned manifest and all five payload checksums matched. |
| Rollback ZIP from `v2-xyz-demo` | PASS | Independent anonymous curl download returned HTTP 200 and 17,646,768 bytes. The verified digest is `d7f22be0f48b15c1f1f68e61b20f7ab9419eafcc1feaaaef4c5af4d3d7379d30`. ZIP integrity, the extracted launcher checksum and the native profile provenance check passed. |
| Separate `capture-v2-retry.tar.gz` for direct handoff | PASS | `7,366,488` bytes, SHA-256 `285d18d0a29e1d93af6f9195d068e0b2a9b91d0927fd5068ca10eeabbb20be29`. Source and fresh extraction both matched manifest SHA-256 `29cde15ddfd658757dc3fa5c88babd110d67c39476e6f2410e24e606123cf4ad` and all 11 payload checksums. The extracted directory matched the original byte for byte. The operator transfers this archive directly outside Git and GitHub Releases. |

[Clone and build](../../README.md) · [Asset verification and replay](../../docs/XYZ_CPP_RUNTIME.md)

## Host verification

- PASS for Markdown links and Bash block syntax. The host package names resolved in the distro's package index. System-only CMake configure reported missing json-c development metadata. Clean-source Release build and install succeeded with the documented existing local SDK. The software EGL run passed all six CTests. No system packages were installed for this check.
- PASS for paired and stabilized replay using C01 downloaded from GitHub and the freshly extracted handoff capture. Both decoded 840/840 at 30 FPS. The paired stream carried the expected source ID on both panels for each frame. The decoded framehash files matched the reviewed cleanup exactly.
- UNVERIFIED for a fresh live Pi run. C02 calibration remains FAIL. The stabilization algorithm, profile and Pi deploy were outside the documentation follow-up.

## Preservation

The original checkout stayed on `main` at `68e71d3` while the separate cleanup worktree and integration clone handled the release. The pre-integration snapshot covered Git status, the index, stash, ignored paths and SHA-256 for the eight modified files and 18 untracked C02 files. The checksum manifest SHA-256 was `5dc655405f3da68729f8b508eb743fa902b09e3621ada844395c1231b74ddf98`. Original `PROGRESS.md` was `3795fd824bf97541916d7e239597f95d5d540adaeba40943d5b151c800605a13` and original `docs/DAY3C_C02.md` was `368cf2f076fb0bde41ad26ce32a0641dab1856f0fcb0610ed1bddcf343a7cfb9`. Those local edits and diagnostics are outside the follow-up commit.
