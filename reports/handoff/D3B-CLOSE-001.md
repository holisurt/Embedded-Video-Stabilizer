# Phase 3B final handoff

**PASS — Experimental Live Roll at 540p30 on Raspberry Pi 4.** The project owner accepted the final HDMI demo and supplied the results below. The tested HDMI preview fix is `914452f5cb562bb441ba8f2c2145a9ad0626ac76`. This closeout records the acceptance in Git and preserves the experimental roll-only scope. Phase 3C has not started.

## Final HDMI demo

| Metric | Owner-reported result |
| --- | --- |
| Camera profile | 960×540 at nominal 30 FPS |
| Measured processing cadence | 30.0127 FPS |
| Complete preview frames written to the FFplay pipe | 600/600 |
| Preview drops | 0 |
| Roll RMS reduction | 65.0007% |
| Frozen effective camera–IMU offset | −3 ms |
| Maximum IMU interval | 9.320 ms |
| Mean sensor-to-pipe completion latency | 579.36 ms |

The accepted configuration keeps the Phase 3A provisional roll axis, 200 Hz native IMU target, 15-frame lookahead, 0.85 smoothing strength and 1.15× crop. The demo used the independent preview writer to send paired RAW and STABILIZED views. The delivery count records complete writes to FFplay, and the latency ends at that write boundary. Phase 3B retains sequential post-capture hardware H.264 for recording the paired streams.

## Limitations

- Stabilization is roll-only and remains experimental.
- Feature displacement RMS increased by 24.94% even though roll RMS decreased.
- Physical display latency was unmeasured.
- The final stationary phase was imperfect.

## Evidence and reproducibility

The sealed final `demo` and `evaluate-demo` directories were unavailable in the shared workspace at closeout. The table is therefore attributed to the owner's report. Exact final stage seal digests, frame and byte ledgers, thermal logs and the per-frame quality trace could not be independently checked from that report.

The earlier sealed headless result remains independently verified at 600/600 GPU frames, 30.022362 steady FPS and 77.846031% roll RMS reduction. The prior HDMI stationary run remains FAIL with 104/600 complete preview writes, 496 preview drops and all 600 GPU frames retained. At closeout the host reverified all 91 files referenced by the six headless PASS manifests and the historical HDMI FAIL manifest. The original B04.2 IMU timing failure remains documented in its handoff. [Compact evidence and original manifest references](../evidence/phase3b/) · [B04.2 investigation](D3B-B04-IMU-DIAG.md)

The application source and existing checkpoints are unchanged by this closeout. Existing host and native verification records remain in the HDMI fix handoff. No tests, deployments or physical experiments were rerun for closure. Private video, raw evidence archives, build artifacts and credentials remain outside Git. [HDMI fix and operator protocol](D3B-HDMI-001.md)
