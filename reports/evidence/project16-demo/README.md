# Project 16 final demo evidence

The course ZIP and exact Pi deployment archive are attached to the [Project 16 demo release](https://github.com/holisurt/Embedded-Video-Stabilizer/releases/tag/project16-demo-20261218). Open the ZIP's two MP4s for projection. It also includes the original LAN MPEG-TS and a package manifest. [Live runbook](../../../docs/EXPERIMENTAL_XYZ.md) · [Vietnamese results](../../PROJECT16_RESULTS.vi.md)

| Release asset | Contents |
| --- | --- |
| `Project16_EmbeddedVideoStabilizer_HaTrungDung_PhamHuyHoang_HaDuyenHung.zip` | Course handoff with the 840-frame offline comparison, the 416-frame live MP4 and original `received.ts`, instructions and results |
| `experimental-xyz-bounded.tar` | Exact source archive extracted onto the Pi, including the accepted C01 bundle, profile, configs and deployment manifest |

The videos and archive are release assets so they remain outside Git history. Use the release page for the course ZIP. The C01 deployment archive downloads directly over HTTPS:

```bash
curl --fail --show-error --silent --location --output experimental-xyz-bounded.tar \
  https://github.com/holisurt/Embedded-Video-Stabilizer/releases/download/project16-demo-20261218/experimental-xyz-bounded.tar
```

## Deployed source

The live sender ran from `/home/pi/project16-day3/experimental-xyz.pNSrKVqQ`. Its source revision is `8877ce6e43586992b56f0f055351e65ee951182b` in the temporary deployment checkout, based on `e9955e718e148ac9adc708a0810c9021813d3ef1`. The laptop development tree was dirty. The Pi directory was extracted from a Git archive, and the runtime metadata records `working_tree_dirty: null`. Read-only SSH rechecked every deployed payload against [DEPLOY-SHA256SUMS](DEPLOY-SHA256SUMS). The release TAR is the original deployed archive, with SHA-256 `04d643e231f9dec8c07ea907cf3ae5b5b7db696952af86515d9fdbc0dfcd5d56`. The ARM64 libraries were built separately and reside in `build/day3b/` on Pi. [Native build provenance](../../handoff/D3C-EXPERIMENTAL-XYZ-LIVE.md)

The branch copies of the following match the archived files byte for byte:

- `C02-XYZ-experimental-profile.json` and `scripts/experimental_xyz.py`
- `scripts/day3c_headless.py` and `scripts/day3c_lan.py`
- `src/embedded_video_stabilizer/calibration/__init__.py`, `live_roll.py` and `roll_stream.py`

The archive also captured laptop changes to `scripts/c01_preview.py`, `scripts/c02_pitch_step.py`, `scripts/c02_yaw_step.py`, `scripts/day3c_extrinsics.py`, `scripts/deploy_pi_day3.sh` and `src/embedded_video_stabilizer/temporary_rig.py` for calibration capture diagnostics. Those edits remain local. The live caller's C01 verifier, pinned constants, roll config, camera signature, frame validator and associated constants in the two shared modules match the branch baseline. The exact full snapshot remains available in the TAR.

The profile hashed to `33b0e8add49e23b471b8ed139e2da2896bc57570e9a23c2b31fe21c14c454c0e` on both Pi and laptop. Its C01 manifest digest is `08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f`. Its approved comparison digest is `af8fe73791c79cad315c8d4b4922bc6ea08bb4994603c15378f66993268e272f`. The mode uses the supplied R_CI, +23 ms, strength 1.0, crop 1.12× and 15-frame lookahead. C02 remains FAIL.

## Verified media

| File | Frames · duration · size | SHA-256 |
| --- | --- | --- |
| `C02-XYZ-RAW-vs-STABILIZED-experimental.mp4` | 840 · 28.000 s · 1920×576 | `af8fe73791c79cad315c8d4b4922bc6ea08bb4994603c15378f66993268e272f` |
| `received.ts` | 416 · 13.867 s · 960×540 | `1dc9831eb75d5cf20a1be8aa78658fb6c8e85013a9f4ca044de5c888837ac842` |
| `C02-XYZ-live-STABILIZED.mp4` | 416 · 13.867 s · 960×540 | `c772812cb1ca637791ac0000bfb0aba870f995a77a02784c29fbc6c960988bbd` |

All files carry H.264 at 30 fps. FFprobe counted frames and strict FFmpeg decoded each clip fully. The live MP4 uses stream copy. Its 416 decoded frame hashes match the original TS in order. The final motion TS matches the Pi's sealed sender tap byte for byte. Its 38,399 MPEG-TS packets passed sync, transport-error and continuity counter checks. The sender decision ledger identifies source IDs 196, 210, 347 and 372 as invalid due to IMU discontinuity. [Run measurements](measurements.json)
