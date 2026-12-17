"""Synthetic C01 image acquisition and sealed fit/holdout bundle boundaries."""

from contextlib import nullcontext, redirect_stdout
from dataclasses import replace
from http.client import HTTPConnection
import os
from time import sleep
from types import SimpleNamespace
from io import StringIO
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

import cv2
import numpy as np

from embedded_video_stabilizer import day3, temporary_rig as roll
from embedded_video_stabilizer.capture import CameraFrame, boottime_ns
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
                if options["limit_frames"] <= c01.BURST_FRAMES or not options["verify_transform"]:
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

        with SyntheticCamera(limit_frames=1000, verify_transform=True) as camera:
            with self.assertRaisesRegex(RuntimeError, "ScalerCrop"):
                with c01.LiveShots(camera, SIGNATURE, None) as live:
                    live.shot()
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

                def shot():
                    nonlocal counter
                    pose = next(images)
                    image = (np.full((540, 960, 3), 95, dtype=np.uint8) if pose is None else render(pose))
                    sensor = 1_000_000_000 + counter * 2_000_000_000
                    counter += 1
                    pixels = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
                    last = CameraFrame(counter*90+59, counter*90+59, sensor, 8_000, sensor+50_000, CROP, pixels)
                    first = replace(last, frame_id=last.frame_id-59, camera_sequence=last.camera_sequence-59,
                                    sensor_timestamp_ns=sensor-100, host_observation_ns=sensor-50)
                    return c01.Shot(sensor-150, first, last)
                return lambda *_: nullcontext(SimpleNamespace(shot=shot))

            def camera_factory(*_args, **_options):
                return nullcontext(SimpleNamespace(configuration=CONFIG))

            def supplement(source, target, poses, *options, expected=0):
                collect = c01.collect
                with (patch.object(c01, "LiveShots", attempt(poses)),
                      patch.object(c01, "collect", side_effect=lambda *args, **kwargs: collect(
                          *args, **kwargs, camera_factory=camera_factory)),
                      patch.object(c01, "Preview") as preview,
                      patch.object(day3, "require_pi"),
                      patch.object(day3, "require_ready") as ready,
                      patch("sys.argv", ["c01", c01.SUPPLEMENT, "--source", str(source),
                                         "--output", str(target), *options])):
                    self.assertEqual(c01.main(), expected)
                    if expected == 0:
                        self.assertEqual(preview.call_args.args, (8765,))
                    else:
                        ready.assert_not_called()
                        preview.assert_not_called()

            with patch.object(c01, "FIT_MANIFEST", pin), patch.object(day3, "require_local_confirmation"):
                signature = c01.approved_signature(proof)
                fit_capture, frozen = root / "fit-capture", root / "frozen"
                holdout_capture, validation = root / "holdout-capture", root / "validation"
                with patch.object(c01, "LiveShots", attempt((None, *FIT_POSES))):
                    self.assertEqual(c01.execute(fit_capture, "capture-fit", lambda target: c01.collect(
                        target, "fit", signature, board, proof, None, camera_factory=camera_factory)), 0)
                fit_info = read_json(fit_capture / "capture.json")
                self.assertFalse(fit_info["attempts"][0]["selected"])
                self.assertTrue((fit_capture / "images/01-1.png").is_file())
                # Exercise legacy bundle loading alongside the new holdout schema.
                fit_info.pop("shot_schema")
                write_json(fit_capture / "capture.json", fit_info)
                (fit_capture / "SHA256SUMS").write_text(day3.evidence_manifest(fit_capture), encoding="utf-8")
                self.assertEqual(c01.execute(frozen, "fit", lambda target: c01.fit_intrinsics(target, fit_capture)), 0,
                                 read_json(frozen / "outcome.json"))
                frozen_seal, _ = c01.frozen_model(frozen)
                with patch.object(c01, "LiveShots", attempt(HOLDOUT_POSES)):
                    self.assertEqual(c01.execute(holdout_capture, "capture-holdout", lambda target: c01.collect(
                        target, "holdout", signature, board, proof, frozen_seal, camera_factory=camera_factory)), 0)
                self.assertEqual(c01.execute(validation, "validate", lambda target: c01.validate_intrinsics(
                    target, holdout_capture, frozen)), 0, read_json(validation / "outcome.json"))
                intrinsics = read_json(validation / "intrinsics.json")
                self.assertEqual(intrinsics["c01_intrinsics_validation"], "PASS")
                self.assertNotIn("R_ci", intrinsics)
                self.assertNotIn("imu_to_camera_offset_ns", intrinsics)
                self.assertEqual(c01.frozen_model(frozen)[0], frozen_seal)

                # Synthetic holdout with both upper regions missing and both lower regions occupied.
                holdout_miss = root / "holdout-upper-corner-miss"
                missed_top = [(x + shift, y + 50, *rest)
                              for (x, y, *rest), shift in zip(HOLDOUT_POSES[:2], (50, -50), strict=True)]
                with patch.object(c01, "LiveShots", attempt((*missed_top, *HOLDOUT_POSES[2:]))):
                    self.assertEqual(c01.execute(holdout_miss, "capture-holdout", lambda target: c01.collect(
                        target, "holdout", signature, board, proof, frozen_seal, camera_factory=camera_factory)), 0)
                failed_holdout = root / "validation-upper-corner-miss"
                self.assertEqual(c01.execute(failed_holdout, "validate", lambda target: c01.validate_intrinsics(
                    target, holdout_miss, frozen)), 1)
                report = read_json(failed_holdout / "metrics.json")
                self.assertEqual(report["failed_gates"],
                                 ["holdout inner corners lack image grid or extreme-corner coverage"])
                self.assertEqual(report["coverage"]["outer_corner_regions"],
                                 {"top_left": False, "top_right": False, "bottom_left": True, "bottom_right": True})
                holdout_seal = c01.checked_bundle(holdout_miss, "capture-holdout")
                old_session = read_json(holdout_miss / "capture.json")
                other_fit = root / "other-frozen-seal"
                copytree(frozen, other_fit)
                write_json(other_fit / "synthetic-extra.json", {"fixture": True})
                (other_fit / "SHA256SUMS").write_text(day3.evidence_manifest(other_fit), encoding="utf-8")
                supplement(holdout_miss, root / "mismatched-frozen", (),
                           "--role", "holdout", "--frozen", str(other_fit), expected=1)
                counter = 0  # Simulate reboot between acquisition sessions.
                fixed_holdout = root / "holdout-supplemented"
                options = ("--role", "holdout", "--frozen", str(frozen))
                supplement(holdout_miss, fixed_holdout, (None, HOLDOUT_POSES[1], *HOLDOUT_POSES[:2]), *options)
                self.assertEqual(c01.checked_bundle(holdout_miss, "capture-holdout"), holdout_seal)
                shots = read_json(fixed_holdout / "capture.json")["attempts"]
                self.assertEqual([(row["slot"], row["selected"]) for row in shots],
                                 [(1, False), (1, False), (1, True), (2, True)])
                self.assertLess(shots[0]["sensor_ns"], old_session["attempts"][0]["sensor_ns"])
                provenance = read_json(fixed_holdout / "provenance.json")
                self.assertEqual(provenance["frozen_manifest_sha256"], frozen_seal)
                self.assertEqual(provenance["source_manifest_sha256"], holdout_seal)
                self.assertEqual([row["origin"] for row in provenance["views"]], ["replacement"] * 2 + ["source"] * 6)
                for row in provenance["views"][2:]:
                    self.assertEqual(row["session_id"], old_session["session_id"])
                    self.assertEqual((fixed_holdout / row["image"]).read_bytes(),
                                     (holdout_miss / row["original_image"]).read_bytes())
                revalidation = root / "revalidation"
                self.assertEqual(c01.execute(revalidation, "validate", lambda target: c01.validate_intrinsics(
                    target, fixed_holdout, frozen)), 0, read_json(revalidation / "outcome.json"))
                self.assertEqual(len(read_json(revalidation / "holdout-corners.json")["views"]), 8)
                result = read_json(revalidation / "intrinsics.json")
                self.assertEqual((result["K"], result["D"]), (intrinsics["K"], intrinsics["D"]))
                self.assertEqual(result["frozen_manifest_sha256"], frozen_seal)
                with self.assertRaisesRegex(ValueError, "exactly the frozen fit"):
                    c01.validate_intrinsics(revalidation, fixed_holdout, other_fit)

                # A replacement with valid outer-region coverage can still be too similar to fit.
                x, *rest = FIT_POSES[4]
                duplicate = root / "holdout-near-fit"
                supplement(holdout_miss, duplicate, ((x + 1, *rest), HOLDOUT_POSES[1]), *options)
                rejected = root / "rejected-near-fit"
                self.assertEqual(c01.execute(rejected, "validate", lambda target: c01.validate_intrinsics(
                    target, duplicate, frozen)), 1)
                report = read_json(rejected / "metrics.json")
                self.assertIn("Holdout contains a near-duplicate view", report["failed_gates"])
                self.assertLess(report["min_corner_registration_rms_to_fit_px"],
                                c01.model.LIMITS["holdout_min_view_separation_px"])
                self.assertEqual(c01.frozen_model(frozen)[0], frozen_seal)

                # Reproduce a passing capture whose fit lacks all four extreme regions.
                missed = list(FIT_POSES)
                for index in (4, 5, 6, 7, 8, 11):
                    x, y, *rest = missed[index]
                    missed[index] = (x + (65 if x < 480 else -65), y + (50 if y < 270 else -50), *rest)
                source = root / "original-corner-miss"
                with patch.object(c01, "LiveShots", attempt(missed)):
                    self.assertEqual(c01.execute(source, "capture-fit", lambda target: c01.collect(
                        target, "fit", signature, board, proof, None, camera_factory=camera_factory)), 0)
                failed = root / "original-fit"
                self.assertEqual(c01.execute(failed, "fit", lambda target: c01.fit_intrinsics(target, source)), 1)
                report = read_json(failed / "metrics.json")
                self.assertEqual(report["failed_gates"], ["fit inner corners lack image grid or extreme-corner coverage"])
                self.assertFalse(any(report["coverage"]["outer_corner_regions"].values()))
                source_info = read_json(source / "capture.json")
                source_seal = c01.checked_bundle(source, "capture-fit")

                # A synthetic reboot resets both the BOOTTIME and camera sequence counters.
                counter = 0
                supplemented = root / "supplemented"
                supplement(source, supplemented, (None, FIT_POSES[5], *FIT_POSES[4:8]))
                self.assertEqual(c01.checked_bundle(source, "capture-fit"), source_seal)
                extra = read_json(supplemented / "capture.json")
                self.assertEqual([row["slot"] for row in extra["attempts"]], [5, 5, 5, 6, 7, 8])
                self.assertFalse(extra["attempts"][0]["selected"])
                self.assertFalse(extra["attempts"][1]["selected"])
                self.assertTrue(extra["attempts"][1]["outer_corner_regions"]["top_right"])
                self.assertLess(extra["attempts"][0]["sensor_ns"], source_info["attempts"][3]["sensor_ns"])
                provenance = read_json(supplemented / "provenance.json")
                self.assertEqual(provenance["source_manifest_sha256"], source_seal)
                self.assertEqual([row["slot"] for row in provenance["views"] if row["origin"] == "replacement"],
                                 [5, 6, 7, 8])
                for row in provenance["views"]:
                    if row["origin"] == "source":
                        self.assertEqual(row["session_id"], source_info["session_id"])
                        self.assertEqual((supplemented / row["image"]).read_bytes(),
                                         (source / row["original_image"]).read_bytes())
                refit = root / "refit"
                self.assertEqual(c01.execute(refit, "fit", lambda target: c01.fit_intrinsics(target, supplemented)),
                                 0, read_json(refit / "outcome.json"))
                self.assertTrue(all(read_json(refit / "metrics.json")["coverage"]["outer_corner_regions"].values()))
                retained = supplemented / provenance["views"][0]["image"]
                retained.write_bytes((source / "images/05-1.png").read_bytes())
                (supplemented / "SHA256SUMS").write_text(day3.evidence_manifest(supplemented), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Retained image does not match the source seal"):
                    c01.load_capture(supplemented, "fit")
                (source / "images/05-1.png").write_bytes(b"tampered original image")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    c01.load_capture(source, "fit")

                assert (holdout_capture / "images/01-1.png").is_file()
                (holdout_capture / "images/01-1.png").write_bytes(b"tampered synthetic image")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    c01.load_capture(holdout_capture, "holdout")

    @skipUnless(os.environ.get("EVS_TEST_C01_HTTP") == "1", "Opt-in C01 loopback HTTP socket")
    def test_two_live_shots_with_preview_disconnect(self):
        pixels = np.full((540, 960, 4), 90, dtype=np.uint8)

        class SyntheticCamera:
            configuration = CONFIG
            dropped = 0
            error = None

            def frames(self):
                index = 0
                while True:
                    stamp = boottime_ns()
                    yield CameraFrame(index, index+40, stamp, 8000, stamp+1, CROP, pixels)
                    index += 1
                    sleep(.002)

        def read_preview(port):
            connection = HTTPConnection("127.0.0.1", port, timeout=3)
            connection.request("GET", "/stream.mjpg")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.fp.readline(), b"--frame\r\n")
            response.fp.readline()
            length = int(response.fp.readline().split(b": ")[1])
            self.assertEqual(response.fp.readline(), b"\r\n")
            jpeg = response.fp.read(length)
            response.close()
            connection.close()
            return cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)

        with c01.Preview(0) as preview, c01.LiveShots(SyntheticCamera(), SIGNATURE, preview) as live:
            preview.set_cue("POSE 01/20 Synthetic")
            image = read_preview(preview.server.server_port)
            self.assertEqual(image.shape, (540, 960, 3))
            self.assertGreater(image[15].max(), 140)
            first = live.shot()
            preview.set_cue("POSE 02/20 Synthetic")
            second = live.shot()
            read_preview(preview.server.server_port)
            for shot in (first, second):
                self.assertLess(shot.trigger_ns, shot.first.sensor_timestamp_ns)
                self.assertEqual(shot.last.frame_id - shot.first.frame_id, 59)
                self.assertEqual(shot.last.camera_sequence - shot.first.camera_sequence, 59)
                self.assertTrue(np.all(shot.last.pixels == 90))
            self.assertLess(first.last.frame_id, second.first.frame_id)
