"""Synthetic C01 image acquisition and sealed fit/holdout bundle boundaries."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from embedded_video_stabilizer import day3, temporary_rig as roll
from embedded_video_stabilizer.capture import CameraFrame
from embedded_video_stabilizer.recording import read_json, write_json
from scripts import day3c_intrinsics as c01
from tests.unit.test_c01_model import FIT_POSES, HOLDOUT_POSES, SQUARE_MM, render

CROP = (0, 100, 3280, 1850)
CONFIG = {"main": {"size": list(roll.SIZE), "format": "XRGB8888"}, "sensor": {"bit_depth": 10},
          "rotation_deg": 0, "active_transform": c01.IDENTITY_TRANSFORM, "requested_fps": 30,
          "pixel_byte_order": "BGRX"}
SIGNATURE = roll.stream_signature(0, CONFIG, str(CROP))


class C01IntrinsicsTest(TestCase):
    def test_capture_checks_negotiated_and_per_frame_signature(self):
        class SyntheticCamera:
            configuration = CONFIG
            dropped = 0
            error = None

            def __init__(self, *_args, **options):
                if options["limit_frames"] != c01.BURST_FRAMES or not options["verify_transform"]:
                    raise AssertionError("C01 must use the accepted bounded burst and transform")

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def frames(self):
                pixels = np.zeros((540, 960, 4), dtype=np.uint8)
                for index in range(c01.BURST_FRAMES):
                    stamp = 1_000_000_000 + index * 33_333_333
                    yield CameraFrame(index, index+40, stamp, 8_000, stamp+50_000,
                                      CROP if index == 0 else (0, 100, 3280, 1800), pixels)

        with self.assertRaisesRegex(ValueError, "ScalerCrop"):
            c01.snapshot(SIGNATURE, camera_factory=SyntheticCamera)
        with self.assertRaisesRegex(ValueError, "signature"):
            c01.verify_signature(CONFIG | {"sensor": {"bit_depth": 8}}, str(CROP), SIGNATURE)

    def test_synthetic_sealed_capture_fit_and_independent_holdout(self):
        with TemporaryDirectory() as work, redirect_stdout(StringIO()):
            root = Path(work)
            proof = root / "synthetic-approved-fit"
            proof.mkdir()
            write_json(proof / "fit.json", {"camera_signature": SIGNATURE})
            (proof / "SHA256SUMS").write_text(day3.evidence_manifest(proof), encoding="utf-8")
            pin = day3.digest(proof / "SHA256SUMS")
            counter = 0
            board = c01.board_record("synthetic-9x6", SQUARE_MM)

            def attempt(poses):
                nonlocal counter
                images = iter(poses)

                def snapshot(_signature):
                    nonlocal counter
                    pose = next(images)
                    image = (np.full((540, 960, 3), 95, dtype=np.uint8) if pose is None else render(pose))
                    sensor = 1_000_000_000 + counter * 2_000_000_000
                    counter += 1
                    pixels = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
                    return CONFIG, CameraFrame(c01.BURST_FRAMES-1, 59, sensor, 8_000, sensor+50_000, CROP, pixels)
                return snapshot

            with patch.object(c01, "FIT_MANIFEST", pin), patch.object(day3, "require_local_confirmation"):
                signature = c01.approved_signature(proof)
                fit_capture, frozen = root / "fit-capture", root / "frozen"
                holdout_capture, validation = root / "holdout-capture", root / "validation"
                with patch.object(c01, "snapshot", attempt((None, *FIT_POSES))):
                    self.assertEqual(c01.execute(fit_capture, "capture-fit", lambda target: c01.collect(
                        target, "fit", signature, board, proof, None)), 0)
                fit_info = read_json(fit_capture / "capture.json")
                self.assertFalse(fit_info["attempts"][0]["selected"])
                self.assertTrue((fit_capture / "images/01-1.png").is_file())
                self.assertEqual(c01.execute(frozen, "fit", lambda target: c01.fit_intrinsics(target, fit_capture)), 0,
                                 read_json(frozen / "outcome.json"))
                frozen_seal, _ = c01.frozen_model(frozen)
                with patch.object(c01, "snapshot", attempt(HOLDOUT_POSES)):
                    self.assertEqual(c01.execute(holdout_capture, "capture-holdout", lambda target: c01.collect(
                        target, "holdout", signature, board, proof, frozen_seal)), 0)
                self.assertEqual(c01.execute(validation, "validate", lambda target: c01.validate_intrinsics(
                    target, holdout_capture, frozen)), 0, read_json(validation / "outcome.json"))
                intrinsics = read_json(validation / "intrinsics.json")
                self.assertEqual(intrinsics["c01_intrinsics_validation"], "PASS")
                self.assertNotIn("R_ci", intrinsics)
                self.assertNotIn("imu_to_camera_offset_ns", intrinsics)
                self.assertEqual(c01.frozen_model(frozen)[0], frozen_seal)
                assert (holdout_capture / "images/01-1.png").is_file()
                (holdout_capture / "images/01-1.png").write_bytes(b"tampered synthetic image")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    c01.load_capture(holdout_capture, "holdout")
