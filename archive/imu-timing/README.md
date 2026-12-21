# Pre-rig IMU timing experiments

Use the [IMU timing handoff](../../reports/handoff/D2XX-CLOSE-001.md#reproduction) for the acquisition matrix, gap audit, endurance run and timing summaries. These scripts exercise the hybrid acquisition modes and expect the historical ledger columns. Run from the repository root or the scoped hybrid deployment directory. Use fresh output paths.

To summarize the earlier stationary-window and drift investigation, use the original ignored evidence layout with its bias report and the rejected-window CSV. For evidence packaging, the input needs the `original`, `matrix`, `analysis`, `preflight` and `sustained` directories under the repository root. Run packaging from a full checkout so the handoff and Git revision are available.

```bash
python3 archive/imu-timing/summarize_day2x_imu.py outputs/day2x \
  --rejected outputs/day2/pi-540p-imu-rejected.csv
python3 archive/imu-timing/package_imu_timing_evidence.py outputs/day2xx \
  outputs/fresh-imu-timing.tar.gz
```

For the roll-only diagnostics, continue using the live runbook and its `embedded_video_stabilizer.imu_audit` command. [Roll-only demo](../../docs/DAY3B_LIVE.md)
