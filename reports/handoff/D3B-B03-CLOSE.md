# D3B-B03 closeout — Raspberry Pi 4 recorded GPU replay

**PASS, accepted by the Technical Lead.** Accepted source is `34d6fd8aeb319ea05fc49f930735ca9f75584871` on `development/day3-prototype-v1`. The operator used Pi deployment `run.Y7GYMdah` and reported the ARM64 build and 3/3 native CTests PASS. The replay JSONs independently identify V3D 4.2.14.0, EGL 1.5 and OpenGL ES 3.1. The copied run manifests verify 15 payload files plus the three manifest files. Each replay identifies the accepted Phase 3A calibration, fit, evaluation and reference manifest hashes.

| Recorded experiment | Accepted result |
| --- | --- |
| GPU parity | 600/600 frames, worst-frame MAE 0.10952225, worst-frame P99 1, max channel error 4, mask agreement 100%, eight synthetic geometry cases PASS and zero maximum invalid fraction. |
| Unpaced | 38.488264 FPS overall, 39.099108 FPS steady and 91.267203 synchronous warp calls/s. Warp median/P95 10.983171/11.078962 ms, decision median 15.188922 ms and wall 15.589168 s. |
| Paced | 30.0068519 FPS steady against the 29.7 gate. Overall including lead and tail 25.224080 FPS. Warp median/P95 11.124042/12.743809 ms, decision P95 16.902819 ms. Arrival lateness median/P95/P99 2.615394/20.330435/22.187770 ms, peak Python RSS 263328 KiB and wall 23.786794 s. |

All runs retained the exact 600 source IDs and timestamps with zero invalid, bypassed or dropped frames. Peaks were 16/24 retained frames and 192/192 IMU pose slots. Start and end flag observations were `0x0`, with no newly occurring throttling or undervoltage reported. Ten IMU discontinuities belong to the Phase 3A source recording and fall outside the section used for its 600 camera frames. These checks cover recorded replay. Live acquisition and independent live visual quality have separate gates.

## Evidence verification

The transferred workset is `day3b-20261215T160522Z` under the operator's local B03 evidence directory. For each `parity`, `unpaced` and `paced` directory, `sha256sum -c SHA256SUMS` verifies the listed files. The host also compared the complete directory inventory against each manifest, linked each sealed experiment to the accepted Phase 3A manifests and checked all eight geometry cases. Manifest fingerprints are SHA-256 of each manifest file.

| Run | Manifest fingerprint |
| --- | --- |
| parity | `72c39ecb939c6c46b3d43a68903ca7b498f72a97d3a11d0a691b45ceba64a72a` |
| unpaced | `1586f38426a6eb8fcfb259e8f1877fe00155942975919779f1fd8b1e601d8a34` |
| paced | `5f8c066343088ce5731513b2680167a2a2baea59e94d03ca6049e6625c8949e8` |

The sanitized package under `outputs/day3b-b04/b03-share` contains allowlisted numeric summaries and derived ledgers and passed its own manifest check. The transferred originals were read only. The accepted Phase 3A revision remains `32e461d` and `main` remains at `e50846b`.
