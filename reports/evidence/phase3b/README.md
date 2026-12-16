# Phase 3B closeout evidence index

[summary.json](summary.json) records the owner's accepted final HDMI measurements alongside the previously verified headless and failed-preview results. The final `demo` and `evaluate-demo` run directories and seals were unavailable in the shared workspace at closeout. The summary labels those final measurements as owner-reported.

[preview-review.json](preview-review.json) is the existing HDMI continuation proof for the tested source revision. It binds the preview release to the protected runtime fingerprint, native timing qualification and six accepted headless manifests.

The [source manifests](source-manifests/) are byte-for-byte references copied from the prior local Pi workset. All 91 entries across the seven original manifests were verified against the complete local source data before the copies were made. The copies retain paths to frames, logs and media in the original workset. Use the complete original run directories when checking those leaf manifests. This repository includes compact numeric summaries and manifest references; private videos, raw evidence archives and generated build files remain local.

Check the distributed copies from this directory with `sha256sum --strict -c SHA256SUMS`. [Final handoff](../../handoff/D3B-CLOSE-001.md)
