# EXP05C.1b.3 - B2B regression and controlled IMU discontinuities

This experiment reuses the already-passed executable and shared libraries from
EXP05C1B2B/run_20261221_152847_xrQ6ZG. It does not rebuild, patch source, install
software, or change calibration, crop, pose, lookahead or previous results.
The comparison is B1 Copy vs B2B Direct, using the same BGR4 V4L2 encoder.

## Run on Pi

```bash
cd ~/project16-exp/scripts
python3 -m zipfile -e exp05c1b3.zip .
cd exp05c1b3
bash exp05c1b3.sh
```

Default: 3 pairs of sealed 840-frame, paced 960x540/30 replays (alternating
order), then two audit replays on a synthetic IMU-gap fixture. The gap fixture
removes samples in 80 ms and 150 ms windows at 8 and 18 seconds relative to the
first camera sensor timestamp, accounting for the original camera-IMU offset.
The actual intervals between surviving IMU samples are recorded. Only the new
IMU CSV differs; source IDs and timestamps are retained. The original capture
JSON is reused for the gyro bias, not presented as metadata for a newly captured
session. Raw input video and camera CSV remain untouched. Unsupported frames may
be legitimately classified invalid by the original stabilization algorithm.
Both paths must match all source decisions, valid-pixel counts, pose and H, plus
exact pre-encode image and mask hashes on the gap audit. Direct audit rotates
all four encoder DMA-BUF slots. Audit timings are excluded from the benchmark.

Run `bash exp05c1b3.sh --help` for optional paths or `--repeats 2` to shorten the
paired portion. Default requires 6 GB free for two audit dumps. Existing run
directories must be retained. No camera or IMU device acquisition required.

## Decision rules

FAIL: integrity, runtime, source lineage, buffer ownership, expected gap
rejection, decoded frame count or raw image/mask parity failed.
REVIEW: decoded frame hashes differ, a run falls below 29.7 steady submit FPS,
nonzero throttling flags, or median Direct CPU/outside-capture P95 benefit does
not reproduce. Hash difference alone does not prove geometric failure: the
encoder may produce different compressed data across runs. No thresholds are
relaxed automatically.
PASS: all checks and guardrails pass. Medians summarize per-run metrics, not
pooled percentiles. Each timed replay is a new process, so these tests do not
establish a continuous soak or live, paired, network, or display performance.
C02 remains FAIL. Direct path still uses CPU rectification and 32,640-byte
compact validity-count readback; no claim of zero internal driver copies.

## Output

Fresh ~/project16-exp/results/EXP05C1B3/run_* directory. Report, verification
JSON, comparison CSV, logs and per-frame SHA-256 hash files are written there.
Send the terminal summary or EXP05C1B3-evidence.zip (small archive of ledgers and
reports; no video or multi-GB raw dumps). All original and new raw audit data
remain on Pi. No automatic deletion of old results.

## Local checks before packaging

Python syntax, Bash syntax, synthetic gap creation and both sealed and gap
ledger verification (including deliberate wrong valid count), and FFmpeg
framehash on a short generated H.264 clip passed in the authoring environment.
The complete harness has not yet run on a Raspberry Pi; actual fixture behavior,
encoder output and resource measurements require the on-device experiment.
