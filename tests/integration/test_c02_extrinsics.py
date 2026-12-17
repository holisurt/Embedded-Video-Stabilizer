"""Synthetic capture ledgers, projected corners and C02 fit/holdout seals."""

from ast import literal_eval
from contextlib import nullcontext, redirect_stdout
from io import StringIO
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from embedded_video_stabilizer import day3, temporary_rig as roll
from embedded_video_stabilizer.capture import CameraFrame
from embedded_video_stabilizer.recording import frame_pts_ns, read_json, rows, write_json, write_rows
from scripts import c01_model, day3c_cpu as c03, day3c_extrinsics as c02
from scripts import day3c_intrinsics as c01
from tests.unit.test_c02_rotation import D, K, R_CI, fixture

CROP = "(688, 700, 1920, 1080)"
CONFIG = {"main": {"size": list(roll.SIZE), "format": "XRGB8888"},
          "sensor": {"bit_depth": 10, "output_size": [1920, 1080]}, "active_transform": c01.IDENTITY_TRANSFORM,
          "rotation_deg": 0, "requested_fps": 30, "pixel_byte_order": "BGRX"}
SIGNATURE = roll.stream_signature(0, CONFIG, CROP)
OFFSET = -7_000_000
SECONDS = 4
NATIVE_DIGEST = "a" * 64


def synthesize_take(path: Path, role: str, phase: float, c01_digest: str, epoch: int,
                    frozen: str | None = None, exposure_us: int | None = None) -> list[np.ndarray]:
    """Write sealed synthetic camera/IMU ledgers and supply projected detections separately."""
    frames = SECONDS * roll.FPS
    motion, times, rates = fixture(OFFSET, phase, epoch_ns=epoch, frames=frames)
    stamps = [motion.starts_ns[0], *motion.ends_ns]
    bias = np.array([.011, -.009, .013])
    prefix = np.arange(times[0]-1_100_000_000, times[0], 5_000_000)
    imu_ns = np.concatenate((prefix, times))
    biased_rates = np.concatenate((np.zeros((len(prefix), 3)), rates)) + bias
    gain = () if exposure_us is None else (6.25, 1.05)
    write_rows(path / "frames.csv", roll.CAM_HEADER + (roll.CAM_GAIN_HEADER if gain else ()),
               ((i, i+57, stamp, exposure_us or 4000, stamp+200_000, frame_pts_ns(i, roll.FPS), "queued", CROP, *gain)
                for i, stamp in enumerate(stamps)))
    write_rows(path / "cues.csv", ("cue", "terminal_boottime_ns", "frame_id", "sensor_ns"),
               (("YAW", stamps[0]+200_000, 0, stamps[0]),))
    write_rows(path / "imu.csv",
               ("sample_id", "ready_ns", "read_start_ns", "read_complete_ns",
                "gx_rad_s", "gy_rad_s", "gz_rad_s", "status"),
               ((i, stamp, stamp+1000, stamp+2000, *w, "queued")
                for i, (stamp, w) in enumerate(zip(imu_ns, biased_rates, strict=True))))
    (path / "raw.mp4").write_text(f"synthetic decoder fixture for {role}", encoding="utf-8")
    provenance = {"c01_manifest_sha256": c01_digest, "native_imu_sha256": NATIVE_DIGEST,
                  "frozen_c02_manifest_sha256": frozen, "clocks": c02.CLOCKS, "axes": c02.AXES}
    if exposure_us is not None:
        provenance.update(exposure_profile=c02.exposure_profile(exposure_us), shutter_trial=c02.SHUTTER_TRIAL)
    write_json(path / "capture.json", {
        "status": c02.PROTOCOL, "purpose": role, "session": f"synthetic-session-{role}",
        "size": list(roll.SIZE), "fps": roll.FPS, "frames": frames, "camera": CONFIG,
        "rotate_degrees": 0, "imu_logged": len(imu_ns), "imu_queue_dropped": 0,
        "native_imu_fifo": {"overflow": 0},
        "bias": {"gyro_bias_rad_s": bias.tolist(), "first_sample_id": 20, "last_sample_id": 219},
        "day3": provenance,
    })
    current = cv2.Rodrigues(np.array([.18, -.21, -.08]))[0]
    rotations = [current]
    for relative in motion.visual_rotation:
        current = relative @ current
        rotations.append(current)
    board = c01_model.board_points(18.4)
    detections = [cv2.projectPoints(board, cv2.Rodrigues(R)[0], np.array([-72., -46., 340.]), K, D)[0]
                  .reshape(-1, 2) for R in rotations]
    return [xy[::-1] if i % 7 == 2 else xy for i, xy in enumerate(detections)]


class C02ExtrinsicsTest(TestCase):
    def test_fixed_capture_reaches_camera_and_preserves_actual_metadata(self):
        with TemporaryDirectory() as work, redirect_stdout(StringIO()):
            root = Path(work)
            fixture_path = root / "synthetic-native"
            fixture_path.mkdir()
            synthesize_take(fixture_path, "estimate-a", .2, c02.C01_MANIFEST, 2_000_000_000)
            bias = read_json(fixture_path / "capture.json")["bias"]
            library = root / "synthetic-imu.so"
            library.write_bytes(b"synthetic native IMU")
            source_rows = list(rows(fixture_path / "frames.csv"))
            imu_count = len(list(rows(fixture_path / "imu.csv")))
            pixels = np.broadcast_to(np.uint8(0), (540, 960, 4))
            imu = Mock(error=None, dropped=0, captured=imu_count, native_capacity=32,
                       native_peak=4, native_overflow=0)
            encoder = Mock()
            encoder.completion_summary.return_value = {}

            for role, first_exposure in (("estimate-a", 8998), ("estimate-b", 8000), ("holdout", 10000),
                                         ("estimate-a", 10001)):
                with self.subTest(role=role, first_exposure=first_exposure):
                    output = root / f"{role}-{first_exposure}"

                    def camera_factory(*_args, **kwargs):
                        def frames():
                            for i, row in enumerate(source_rows):
                                frame = CameraFrame(i, int(row["sequence"]), int(row["sensor_ns"]),
                                                    first_exposure if i == 0 else 8998, int(row["observed_ns"]),
                                                    literal_eval(CROP), pixels, analogue_gain=6.4, digital_gain=1.02)
                                kwargs["observe"](frame, "queued")
                                yield frame
                        return nullcontext(SimpleNamespace(
                            frames=frames, configuration=CONFIG, dropped=0, captured=len(source_rows)))

                    def logged(target, *_args, **_kwargs):
                        copyfile(fixture_path / "imu.csv", target / "imu.csv")
                        return nullcontext(imu)

                    frozen = {"native_imu_sha256": day3.digest(library), "exposure_profile": c02.exposure_profile(9000)}
                    options = ["--frozen", str(root / "synthetic-frozen")] if role == "holdout" else []
                    argv = ["capture", role, "--c01", str(root / "synthetic-c01"), "--imu-lib", str(library),
                            "--output", str(output), "--exposure-us", "9000", *options]
                    with (patch.object(c02, "accepted_intrinsics", return_value={"camera_signature": SIGNATURE}),
                          patch.object(c02, "frozen_candidate", return_value=("synthetic-frozen-seal", frozen)),
                          patch.object(c02, "SECONDS", SECONDS), patch.object(day3, "require_pi"),
                          patch.object(day3, "require_ready"), patch.object(roll, "logged_imu", side_effect=logged),
                          patch.object(roll, "startup_bias", return_value=bias),
                          patch.object(roll, "monotonic", side_effect=(0., 1.)),
                          patch.object(roll, "HardwareEncoder", return_value=nullcontext(encoder)),
                          patch.object(roll, "verify_video", return_value={}),
                          patch.object(roll, "CameraSource", side_effect=camera_factory) as camera):
                        self.assertEqual(c02.main(argv), int(first_exposure == 10001))
                        self.assertEqual(camera.call_args.kwargs["fixed_exposure_us"], 9000)
                    meta = read_json(output / "capture.json")["day3"]
                    self.assertEqual(meta["exposure_profile"], c02.exposure_profile(9000))
                    self.assertEqual(meta["shutter_trial"], c02.SHUTTER_TRIAL)
                    first = next(rows(output / "frames.csv"))
                    self.assertEqual((int(first["exposure_us"]), float(first["analogue_gain"]),
                                      float(first["digital_gain"])), (first_exposure, 6.4, 1.02))
                    self.assertEqual((output / "SHA256SUMS").read_text(), day3.evidence_manifest(output))
                    outcome = read_json(output / "outcome.json")
                    if first_exposure == 10001:
                        self.assertIn("outside 8000–10000 us", outcome["reason"])
                    else:
                        self.assertEqual(outcome["analogue_gain_range"], [6.4, 6.4])

    def test_fit_freeze_and_replay_independent_holdout_with_c01_pin(self):
        with TemporaryDirectory() as work, redirect_stdout(StringIO()):
            root = Path(work)
            accepted = root / "synthetic-c01"
            intrinsics = {
                "c01_intrinsics_validation": "PASS", "artifact_type": "C01_INTRINSICS_ONLY", "schema_version": 1,
                "lens_model": "opencv_pinhole_k1_k2_p1_p2_k3", "camera_signature": SIGNATURE,
                "accepted_camera_fit_manifest_sha256": c01.FIT_MANIFEST, "image_size": list(roll.SIZE),
                "K": K.tolist(), "D": D.tolist(), "board": c01.board_record("synthetic-c02", 18.4),
            }

            def write_c01(target):
                write_json(target / "intrinsics.json", intrinsics)
                experiment = read_json(target / "experiment.json")
                experiment["git"]["revision"] = c02.C01_PI_REVISION
                write_json(target / "experiment.json", experiment)
                return {"acceptance": "PASS"}

            self.assertEqual(c01.execute(accepted, "validate", write_c01), 0)
            seal = day3.digest(accepted / "SHA256SUMS")
            detections = {}

            def sealed_take(role, phase, epoch, frozen=None, *, name=None, exposure_us=None):
                path = root / (name or role)

                def record(target):
                    detections[path / "raw.mp4"] = synthesize_take(target, role, phase, seal, epoch, frozen, exposure_us)
                    return {"acceptance": "PASS"}

                self.assertEqual(c01.execute(path, f"capture-{role}", record, protocol=c02.PROTOCOL), 0)
                return path

            def decode(video, *_args):
                # The actual board solver tracks projected corners during the consumer loop.
                active_detection[:] = detections[video]
                frame = np.broadcast_to(np.uint8(0), (540, 960, 3))
                return (frame for _ in range(len(active_detection)))

            active_detection = []
            a = sealed_take("estimate-a", .2, 2_000_000_000)
            b = sealed_take("estimate-b", 1.3, 12_000_000_000)
            frozen = root / "frozen"
            with (patch.object(c02, "C01_MANIFEST", seal), patch.object(c02, "SECONDS", SECONDS),
                  patch.object(c02, "decode_video", side_effect=decode) as decoder,
                  patch.object(c01_model, "detect", side_effect=lambda _frame: active_detection.pop(0))):
                self.assertEqual(c02.main(["fit", "--c01", str(accepted), "--estimate-a", str(a),
                                           "--estimate-b", str(b), "--output", str(frozen)]), 0)
                frozen_sha = c02.c02_bundle(frozen, "fit")
                candidate = read_json(frozen / "frozen.json")
                self.assertEqual(candidate["offset_ns"], OFFSET)
                np.testing.assert_allclose(candidate["R_CI"], R_CI, atol=2e-3, rtol=0)
                self.assertEqual(candidate["c01_manifest_sha256"], seal)
                holdout = sealed_take("holdout", 2.1, 1_500_000_000, frozen_sha)
                validation = root / "validation"
                self.assertEqual(c02.main(["validate", "--c01", str(accepted), "--holdout", str(holdout),
                                           "--frozen", str(frozen), "--output", str(validation)]), 0)
                result = read_json(validation / "extrinsics.json")
                self.assertEqual(result["frozen_c02_manifest_sha256"], frozen_sha)
                self.assertEqual((result["R_CI"], result["offset_ns"]), (candidate["R_CI"], candidate["offset_ns"]))
                self.assertEqual(c02.c02_bundle(frozen, "fit"), frozen_sha)
                # A legacy frozen seal has no exposure fields, so it resolves to auto.
                legacy_frozen = root / "legacy-frozen"
                candidate.pop("exposure_profile")
                for source in candidate["estimate_sources"]:
                    source.pop("exposure_profile")
                self.assertEqual(c01.execute(legacy_frozen, "fit",
                                            lambda target: (write_json(target / "frozen.json", candidate)
                                                            or {"acceptance": "PASS"}), protocol=c02.PROTOCOL), 0)
                self.assertEqual(c02.frozen_candidate(legacy_frozen, intrinsics)[1]["exposure_profile"],
                                 c02.exposure_profile(None))
                self.assertEqual(c02.main(["validate", "--c01", str(accepted), "--holdout", str(a),
                                           "--frozen", str(frozen), "--output", str(root / "reused-fit")]), 2)

                # Real profile binding through the CLI with sealed synthetic capture ledgers.
                fixed_a = sealed_take("estimate-a", .2, 2_000_000_000, name="fixed-a", exposure_us=9000)
                fixed_b = sealed_take("estimate-b", 1.3, 12_000_000_000, name="fixed-b", exposure_us=9000)
                mixed = root / "mixed-fit"
                before = decoder.call_count
                self.assertEqual(c02.main(["fit", "--c01", str(accepted), "--estimate-a", str(fixed_a),
                                           "--estimate-b", str(b), "--output", str(mixed)]), 1)
                self.assertEqual(decoder.call_count, before)
                self.assertIn("A/B exposure profiles differ", read_json(mixed / "outcome.json")["reason"])
                fixed_fit = root / "fixed-fit"
                self.assertEqual(c02.main(["fit", "--c01", str(accepted), "--estimate-a", str(fixed_a),
                                           "--estimate-b", str(fixed_b), "--output", str(fixed_fit)]), 0)
                fixed_seal = c02.c02_bundle(fixed_fit, "fit")
                fixed_candidate = read_json(fixed_fit / "frozen.json")
                self.assertEqual(fixed_candidate["exposure_profile"], c02.exposure_profile(9000))
                self.assertEqual(fixed_candidate["shutter_trial"], c02.SHUTTER_TRIAL)
                wrong_holdout = sealed_take("holdout", 2.1, 1_500_000_000, fixed_seal, name="auto-holdout-on-fixed")
                wrong_validation = root / "wrong-exposure"
                before = decoder.call_count
                self.assertEqual(c02.main(["validate", "--c01", str(accepted), "--holdout", str(wrong_holdout),
                                           "--frozen", str(fixed_fit), "--output", str(wrong_validation)]), 1)
                self.assertEqual(decoder.call_count, before)
                self.assertIn("exposure profile differs", read_json(wrong_validation / "outcome.json")["reason"])
                with (patch.object(day3, "require_pi"), patch.object(day3, "require_ready") as ready,
                      patch.object(c02, "capture") as camera):
                    self.assertEqual(c02.main(["capture", "holdout", "--c01", str(accepted),
                                               "--imu-lib", str(accepted / "intrinsics.json"), "--frozen", str(fixed_fit),
                                               "--output", str(root / "wrong-holdout-capture")]), 1)
                    ready.assert_not_called()
                    camera.assert_not_called()
                fixed_holdout = sealed_take("holdout", 2.1, 1_500_000_000, fixed_seal,
                                           name="fixed-holdout", exposure_us=9000)
                fixed_validation = root / "fixed-validation"
                self.assertEqual(c02.main(["validate", "--c01", str(accepted), "--holdout", str(fixed_holdout),
                                           "--frozen", str(fixed_fit), "--output", str(fixed_validation)]), 0)
                self.assertEqual(read_json(fixed_validation / "extrinsics.json")["exposure_profile"],
                                 c02.exposure_profile(9000))

                c03_input = c03.measured_replay(fixed_a, "estimate-a", accepted, fixed_validation)
                self.assertEqual(c03_input.calibration.imu_to_camera_offset_ns, OFFSET)
                self.assertEqual(c03_input.calibration.status, "measured")
                self.assertEqual(c03_input.metadata["source"]["c02_validation_manifest_sha256"],
                                 c02.c02_bundle(fixed_validation, "validate"))
                self.assertEqual(len(c03.c03.frame_orientations(c03_input).timestamps_ns), SECONDS * roll.FPS)
                with self.assertRaisesRegex(ValueError, "capture must match"):
                    c03.measured_replay(a, "estimate-a", accepted, fixed_validation)

                # Force five unaccepted poses, including one detected frame with a pose jump.
                detected = detections[a / "raw.mp4"]
                detected[21:26] = [None] * 5
                board = c01_model.board_points(18.4)
                detected[22] = cv2.projectPoints(board, np.array([.15, -.1, 1.35]),
                                                np.array([-5., -66., 340.]), K, D)[0].reshape(-1, 2)
                replay = root / "continuity-replay"
                self.assertEqual(c02.main(["fit", "--diagnose-continuity", "--c01", str(accepted),
                                           "--estimate-a", str(a), "--estimate-b", str(b),
                                           "--output", str(replay)]), 1)
                self.assertIn("continuity lost at frame 25", read_json(replay / "outcome.json")["reason"])
                report = read_json(replay / "estimate-a-continuity.json")
                self.assertEqual(report["take"], "estimate-a")
                self.assertEqual(report["failure"]["cue"], "YAW")
                self.assertEqual(report["failure"]["consecutive_unaccepted_frames"], 5)
                self.assertTrue(report["failure"]["detection_lost"])
                self.assertIsNone(report["failure"]["nearest_frame_edge"])
                self.assertEqual(report["last_valid"]["frame_id"], 20)
                jump = next(row for row in report["frames"] if row["frame_id"] == 22)
                self.assertFalse(jump["detection_lost"])
                self.assertEqual(jump["detected_corner_count"], 54)
                self.assertEqual({row["reversed_corner_order"] for row in jump["candidates"]}, {True, False})
                self.assertTrue(all(row["reprojection_rms_px"] is not None and row["rotation_jump_deg"] is not None
                                    and not row["selected"] for row in jump["candidates"]))
                self.assertFalse(report["frames"][-1]["tracking_evaluated"])
                self.assertEqual(read_json(replay / "estimate-b-replay.json")["acceptance"], "PASS")
                self.assertIsNotNone(cv2.imread(str(replay / report["montage"])))
                self.assertEqual((replay / "SHA256SUMS").read_text(), day3.evidence_manifest(replay))
                (accepted / "intrinsics.json").write_text("{}", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    c02.accepted_intrinsics(accepted)
