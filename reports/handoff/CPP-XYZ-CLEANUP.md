# C++ XYZ runtime repository cleanup

## Base and scope

The starting commit was `68e71d35a1c60f91697508de061fcdb3f36662fd`. The original checkout's HEAD, local `main`, cached `origin/main` and `cpp-xyz-paired-crop` tag agreed. The initial inventory used `Project16-TermProject-Root-Audit.md` dated 2026-12-21 and checked references against the committed tree. The cleanup uses a separate worktree on `cleanup/cpp-xyz-runtime-handoff`. A stale earlier worktree registration was present and left in place.

[README](../../README.md) leads with the installed C++ executable and the two live UDP ports. The runbook pins the C01 deployment asset, capture manifest and Python launcher. [Runtime instructions](../../docs/XYZ_CPP_RUNTIME.md)

The complete old-to-new path inventory and the callers checked for each move are in the [archive index](../../archive/). The three archived groups are pre-rig performance and endurance, pre-rig IMU timing, and HDMI preview pipe. The last group's synthetic reader and the other groups' input fixtures remain reproducible with the original data formats. Stored captures, videos, logs and evidence manifests remain in their original locations.

The protected runtime tree, C++ profile, SDK helper, Python runtime, calibration tools and C++ comparison harness match their base blobs. The hybrid deploy list carries the archived performance and timing directories, and both the host smoke and the hybrid deploy still discover the two moved watchdog tests. The analytic offset/gap/crop tests, C03–C06 dependencies, roll live continuation and C01/C02 tooling stay in their existing locations. See the index for retained roll tools requiring a replay before any further move.

## Host evidence

| Check | Status | Observed result |
| --- | --- | --- |
| C01 TAR, sealed capture and launcher | PASS | TAR SHA-256 matched `04d643e2…d5d56`. Verified the extracted C01 manifest and all 5 payloads, the capture manifest and all 11 payloads, and the launcher SHA-256 and profile literals. Used local copies of the inputs. |
| Clean-source host build and install, baseline and cleanup | PASS | CMake Release with `EVS_BUILD_XYZ=ON`, `EVS_TEST_SHADER_FAILURE=ON` and the existing local OpenCV SDK. Build, CTest 6/6 with software EGL, and install all exited 0 on both trees. |
| Sealed capture replay against the tag | PASS | `capture-v2-retry`, 840/840 at 30 FPS in each layout. Exact equality for source IDs, sensor and lookahead timestamps, frame decisions, output indices, poses, all nine homography entries, valid-pixel counts, video PTS and decoded SHA-256 for every frame. Paired additionally decoded the embedded ID on both panels for every frame. |
| Python XYZ comparison on sealed capture | PASS | Stabilized replay and Python reference retained 840/840. Maximum quaternion L2 difference `3.89e-15`, maximum homography entry difference `5.12e-13`, zero pre-encode BGR or mask differences. |
| Synthetic discontinuity fixture | PASS | Native synthetic contract passed on both source trees, with 176/180 frames retained. Dumped BGRA and masks match the native tag byte for byte. |
| Exact Python parity on the discontinuity fixture | FAIL on both trees | The tag applies a correction fade near internal IMU discontinuities. The Python reference uses its original smoothing. Measured orientations agree and smoothed orientations diverge on 36 frames near the cuts. Both revisions give identical metrics, with quaternion L2 max 0.0957361, homography entry max 333.164 and mask XOR fraction 0.018478. Preserved the original assertion and documented the comparison boundary. |
| C++ receiver and preview forwarding | PASS | Replayed stored paired TS over UDP loopback using original packet boundaries. UDP 5610 received 12,232 datagrams and 15,606,444 bytes. Recorded TS and UDP 5611 forward matched the input byte for byte, with zero preview errors. Strict decode was 900/900 at 1920×540/30. SHA-256 `c30a6e6d3dd06b5c6b51de835ad4c11e82c7f96a296148c2c99f7795a89577f5`. |
| Python/Hybrid host smoke | PASS | 98 unit, 53 integration including the opt-in roll UDP loopback, 2 watchdog tests and the five-event SystemC simulation. The opt-in C01 HTTP test was skipped in this invocation and passed in the separate three-test C01 run. |
| Archive script commands | PASS on host | `bash -n` and Python command help passed. Controlled HDMI preview comparison passed. IMU gap, timing-matrix and earlier drift summaries ran on stored logs with fresh outputs. Both evidence packagers ran and all emitted payload checksums matched. Mocked Pi backends exercised both relocated shell runners from outside the repo, producing 16/16 and 14/14 command records, respectively. |
| Cleanup live Pi build, moving-rig camera/IMU capture and FFplay presentation | UNVERIFIED | No Pi session was opened for cleanup. The tagged deployment's historical stationary results are recorded separately. |
| Camera–IMU rotational and time calibration (C02) | FAIL | Independent physical acceptance still requires a successful fit and holdout. The C01 and replay results describe their own inputs. |

The paired `ffmpeg -f framehash` file has SHA-256 `a1e6a0c9cd74e257864d242f06e8be120d78244e3876ba9d7ff478ad82ed7231`. The stabilized file has SHA-256 `6cf487fbaa27519575113ca4678bda36eceb8023e1ebfa348147a19803c99f69`. These are digests of the tables of decoded frame hashes and timestamps. The host evidence bundle contains the build, CTest, replay, UDP and comparison logs.

Commands used for host validation, from a clean source tree with the SDK exported as described in the runbook:

```bash
cmake -S native -B "$build" -DCMAKE_BUILD_TYPE=Release \
  -DEVS_BUILD_XYZ=ON -DEVS_TEST_SHADER_FAILURE=ON -DXYZ_OPENCV_SDK="$sdk"
cmake --build "$build" -j4
EGL_PLATFORM=surfaceless LIBGL_ALWAYS_SOFTWARE=1 ctest --test-dir "$build" --output-on-failure
cmake --install "$build" --prefix "$dist"
EGL_PLATFORM=surfaceless LIBGL_ALWAYS_SOFTWARE=1 EVS_NATIVE_LIBRARY="$build/libevs_gpu.so" \
  EVS_TEST_LAN_LOOPBACK=1 ./scripts/smoke_test_host.sh
EVS_TEST_C01_HTTP=1 PYTHONPATH=src:. PYTHONDONTWRITEBYTECODE=1 \
  python3 -m unittest discover -v -s tests/integration -p test_c01_intrinsics.py
```

Replay follows the [runtime guide](../../docs/XYZ_CPP_RUNTIME.md#replay-parity-and-benchmark). Capture and compare `ffprobe -show_entries stream=width,height,r_frame_rate,time_base:frame=pts,best_effort_timestamp,pkt_duration -of json`, `ffmpeg -v error -xerror -i <mp4> -map 0:v:0 -f framehash` and the deterministic columns of `frames.csv`. Wall-clock timestamps and queue depths are run-dependent.

## C02 worktree evidence

A snapshot using `GIT_OPTIONAL_LOCKS=0` recorded Git status, staged and unstaged diffs, unmerged entries, the index digest, original branch and release refs, the stash list, ignored paths and per-path SHA-256 for the eight modified and 18 untracked files. Before-work and pre-commit snapshots matched byte for byte.

- All 26 files, including both untracked step scripts, their test and 15 local diagnostics, had the same checksums. SHA-256 of the sorted manifest was `5dc655405f3da68729f8b508eb743fa902b09e3621ada844395c1231b74ddf98`.
- The original `PROGRESS.md` SHA-256 was `3795fd824bf97541916d7e239597f95d5d540adaeba40943d5b151c800605a13`.
- The original index SHA-256 was `1e881d248de34925e2625e45c71b1f129f7b0d902a6eff694a71d35232cea1a4`, with zero staged or unmerged paths. The stash tip was `4aa3bc42643bf10a8aac6a75939198839c703dbb`.

The review scope ends at one local commit on the cleanup branch. A later Pi session can check the fresh camera-enabled build and both live layouts using the verified Pi and saved sender/receiver evidence. Review C02 physical acceptance independently.
