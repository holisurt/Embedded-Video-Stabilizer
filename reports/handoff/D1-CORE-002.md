# D1-CORE-002 — Smoothing and CPU warp

**PASS** — updated `calibration`, added `stab/smoothing.py`, `stab/warp.py` and `tests/unit/test_stabilization.py`. Updated PROGRESS, ARCHITECTURE and DECISIONS.

`./scripts/smoke_test_host.sh` exited 0 with 24 unit and 2 integration tests and five SystemC events. Mandatory checks include exact identity pixels, independent 90° roll and pinhole yaw marker locations, inverse mapping, exact centering, black invalid samples, deterministic output, constant pose and zero strength. The bounded window retained the low-frequency slope of 0.002 rad/frame within 1e-5 rad/frame and reduced the alternating shake amplitude to approximately 48.39% in the interior. Peak pending pose count was 16 at the provisioned capacity of 24. The short and full clips preserved every frame through tail drain.

Version 1 calibration preserves the measured dictionary API and validates provenance and physical matrices. The CPU implementation accepts rectified pixels and metadata. The backend-independent request exposes forward and inverse geometry for subsequent EGL/GLES equivalence. Real calibration remains BLOCKED by rig assembly.
