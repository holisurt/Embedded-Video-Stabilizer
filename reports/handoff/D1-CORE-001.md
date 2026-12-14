# D1-CORE-001 — Timing and orientation

**PASS** — implemented and checked in `sync`, `imu`, `stab/orientation.py` and `tests/unit/test_orientation.py`. Updated PROGRESS, ARCHITECTURE and DECISIONS.

- `PYTHONPATH=src python3 -m unittest discover -v -s tests/unit` initially failed one of 16 tests because the fixture added the origin to a boolean and converted it to an integer. A direct probe confirmed the API rejects a boolean. The regression now passes the original value to validation.
- `./scripts/smoke_test_host.sh` exit 0 after the correction, 16 unit tests, 2 integration tests and 5 SystemC events.
- Independently specified -90° basis maps and the noncommuting Y-after-X product agreed within 1e-12 absolute matrix error. Unit norms held within 1e-12 across 20 integration intervals. Irregular intervals at an origin of 9e18 ns preserved queries 11 ns after the mapped start.
- A time-scaled deterministic signal recovered −35 ns and +25 ns exactly on a 5 ns grid. Tests reject low motion, repeated correlation peaks and insufficient common overlap, and verify both signed map directions.
- Integrate native endpoint mean rates as left-multiplied negative world-to-camera increments. Enforce ID, status, gap, clock and coverage guards. Frame times sample the trajectory with shortest-path SLERP. Drift fitting is deferred.

The real motion alignment and extrinsic fit require a rigid camera–IMU rig. Independent sensor recordings are suitable for separate diagnostics.
