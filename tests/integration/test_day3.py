"""Host-only operator workflow tests with synthetic video and gyro evidence."""

from contextlib import contextmanager, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from embedded_video_stabilizer import day3, temporary_rig as roll
from embedded_video_stabilizer.capture import CameraFrame
from embedded_video_stabilizer.imu.mpu6050 import ImuObservation
from embedded_video_stabilizer.recording import frame_pts_ns, read_json, software_writer, write_json, write_rows


class Day3Test(TestCase):
    def test_confirmation_precedes_device_access(self):
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()) as output, \
                patch.object(day3, "preflight") as probe, patch.object(day3.sys.stdin, "isatty", return_value=False):
            target = Path(directory) / "preflight"
            self.assertEqual(day3.main(["preflight", str(target)]), 2)
            probe.assert_not_called()
            self.assertFalse(target.exists())
            self.assertIn("Expected duration", output.getvalue())
            self.assertIn("BLOCKED", output.getvalue())

    def test_preflight_seals_only_once_and_rejects_tampering(self):
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()), \
                patch.object(day3.sys.stdin, "isatty", return_value=True), \
                patch("builtins.input", return_value="READY"), patch.object(day3, "preflight", return_value={}) as probe:
            target = Path(directory) / "preflight"
            self.assertEqual(day3.main(["preflight", str(target)]), 0)
            self.assertEqual(day3.main(["preflight", str(target)]), 2)
            probe.assert_called_once()
            self.assertEqual(len(day3.checked_evidence(target, "preflight")), 64)
            (target / "outcome.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                day3.checked_evidence(target, "preflight")

    def test_camera_frame_rejects_sequence_gaps_even_with_contiguous_ids(self):
        pixels = np.zeros((2, 2, 4), dtype=np.uint8)
        first = CameraFrame(0, 10, 1_000, 100, 2_000, (0, 0, 2, 2), pixels)
        dropped = CameraFrame(1, 12, 33_334_000, 100, 33_500_000, (0, 0, 2, 2), pixels)
        roll.validate_camera_frame(first, 0, None)
        with self.assertRaisesRegex(ValueError, "continuity"):
            roll.validate_camera_frame(dropped, 1, first)

    def test_stationary_bias_gate_preserves_failure_evidence(self):
        samples = [ImuObservation(i, i*5_000_000, i*5_000_000, i*5_000_000+1,
                                  (0, 0, 16384, 0, 110*(-1)**i, 0, 0)) for i in range(200)]

        @contextmanager
        def fake_source(target, *_args, **_kwargs):
            (target / "imu.csv").write_text("synthetic rejected gyro fixture\n")
            yield type("Imu", (), {"error": None, "dropped": 0})()

        with TemporaryDirectory() as directory, redirect_stdout(StringIO()), \
                patch.object(day3, "require_pi"), patch.object(day3, "logged_imu", fake_source), \
                patch.object(day3, "stationary_window", return_value=samples):
            target = Path(directory) / "bias"
            self.assertEqual(day3.run_experiment(target, "stationary", day3.stationary), "FAIL")
            self.assertTrue((target / "imu.csv").is_file())
            self.assertTrue((target / "SHA256SUMS").is_file())
            self.assertFalse((target / "bias.json").exists())
            self.assertGreater(read_json(target / "stationary-window.json")["gyro_std_rad_s"][0], 0.015)

    def test_synthetic_negative_offset_fit_and_independent_offline_cli(self):
        size, seconds = (320, 180), 5
        rng = np.random.default_rng(20)
        reference = cv2.GaussianBlur(rng.integers(0, 256, (size[1], size[0], 3), dtype=np.uint8), (3, 3), 0)
        origin, offset = 7_000_000_000_000, -43_000_000
        axis = np.array([0.31, -0.49, 0.81])
        axis /= np.linalg.norm(axis)
        bias = np.array([0.01, -0.02, 0.03])

        def synthesize(path, purpose, session, phase, provenance):
            frame_count = seconds*roll.FPS
            imu_times = list(range(origin-500_000_000, origin+5_500_000_000, 5_000_000))
            t = (np.array(imu_times) + offset - origin)*1e-9
            rate = (0.09*2*np.pi*1.25*np.cos(2*np.pi*1.25*t + phase)
                    + 0.025*2*np.pi*0.72*np.cos(2*np.pi*0.72*t))
            write_rows(path / "imu.csv", ("sample_id", "ready_ns", "read_start_ns", "read_complete_ns",
                                          "gx_rad_s", "gy_rad_s", "gz_rad_s", "status"), (
                (i, stamp, stamp+10, stamp+25, *omega, "queued")
                for i, (stamp, omega) in enumerate(zip(imu_times, bias + rate[:, None]*axis))
            ))
            pts_ns = [frame_pts_ns(i, roll.FPS) for i in range(frame_count)]
            frames = [(i, 10+i, origin+pts, 2000, origin+pts+3000, pts, "queued", "synthetic fixed crop")
                      for i, pts in enumerate(pts_ns)]
            write_rows(path / "frames.csv", roll.CAM_HEADER, frames)
            with software_writer(path / "raw.mp4", roll.FPS, size) as writer:
                for frame in frames:
                    t = frame[5]*1e-9
                    angle = 0.09*np.sin(2*np.pi*1.25*t+phase) + 0.025*np.sin(2*np.pi*0.72*t)
                    transform = cv2.getRotationMatrix2D(((size[0]-1)/2, (size[1]-1)/2), np.rad2deg(angle), 1)
                    writer.write(cv2.warpAffine(reference, transform, size, borderMode=cv2.BORDER_REFLECT))
            write_json(path / "capture.json", {
                "status": roll.LABEL, "fixture": "synthetic", "purpose": purpose, "session": session,
                "size": list(size), "fps": roll.FPS, "frames": frame_count, "rotate_degrees": 0,
                "camera": {"main": "synthetic", "sensor": "synthetic"}, "imu_logged": len(imu_times),
                "imu_queue_dropped": 0, "bias": {"gyro_bias_rad_s": bias.tolist()},
                "day3": provenance | {"orientation_manifest_sha256": "synthetic", "git": {}},
            })
            return {}

        with TemporaryDirectory() as directory, redirect_stdout(StringIO()), \
                patch.object(roll, "SIZE", size), patch.object(roll, "SECONDS", seconds):
            root = Path(directory)
            calibration, fit, evaluation, output = (root / name for name in ("calibration", "fit", "evaluation", "output"))
            day3.run_experiment(calibration, "calibration",
                                lambda path: synthesize(path, "calibration", "synthetic_calibration", 0, {}))
            self.assertEqual(day3.main(["fit", str(calibration), str(fit)]), 0)
            fitted = read_json(fit / "fit.json")
            self.assertLessEqual(abs(fitted["offset_ns"]-offset), 5_000_000)
            np.testing.assert_allclose(fitted["axis_in_imu"], axis, atol=1e-6)
            fit_hash = day3.checked_evidence(fit, "fit")
            day3.run_experiment(evaluation, "evaluation", lambda path: synthesize(
                path, "evaluation", "synthetic_evaluation", 0.6, {"fit_manifest_sha256": fit_hash},
            ))
            original = day3.digest(evaluation / "raw.mp4")
            self.assertEqual(day3.main(["evaluate", str(evaluation), str(fit), str(output)]), 0)
            result = read_json(output / "result" / "metrics.json")
            self.assertEqual(result["decoded_pairs_and_comparison"], seconds*roll.FPS)
            self.assertGreater(result["rotation_reduction_fraction"], 0.35)
            self.assertTrue((output / "result" / "comparison.mp4").is_file())
            self.assertEqual(day3.digest(evaluation / "raw.mp4"), original)
            self.assertEqual(len(day3.checked_evidence(output, "evaluate")), 64)

            other_fit = root / "other_fit"
            day3.run_experiment(other_fit, "fit", lambda path: day3.fit(path, calibration, "different source"))
            self.assertEqual(day3.main(["evaluate", str(evaluation), str(other_fit), str(root / "wrong-fit")]), 2)
            self.assertFalse((root / "wrong-fit" / "result").exists())
