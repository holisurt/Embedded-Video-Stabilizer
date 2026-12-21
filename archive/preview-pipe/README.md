# HDMI preview pipe experiment

Run this synthetic controlled-reader comparison from the repository root. It uses the shared preview writer and retrieves the old writer from Git at `3bc8010865f649c1ae44ebfa0b61f636ed0de36d`. Use a checkout with that commit in its history.

```bash
PYTHONPATH=src python3 archive/preview-pipe/benchmark_preview_pipe.py --frames 90 --pipe-bytes 4096
```

The output details whole-frame accounting, reader integrity and producer cadence. The optional larger pipe requires a host that permits the requested pipe size. [Experiment and HDMI continuation](../../reports/handoff/D3B-HDMI-001.md)
