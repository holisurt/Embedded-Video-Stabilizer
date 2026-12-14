"""Analytic and synthetic regressions for calibration, smoothing and projective warp."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cv2
import numpy as np

from embedded_video_stabilizer.calibration import load_measured_calibration, validate_calibration
from embedded_video_stabilizer.stab.orientation import from_rotation_vector, to_rotation_matrix
from embedded_video_stabilizer.stab.smoothing import OrientationSmoother
from embedded_video_stabilizer.stab.warp import WarpRequest, center_zoom, rotation_warp, warp_cpu

IDENTITY = (1, 0, 0, 0)


def calibration_record():
    return {
        "schema_version": 1, "status": "synthetic", "image_size_px": [101, 81],
        "K": [[80, 0, 50], [0, 80, 40], [0, 0, 1]], "D": [0] * 5,
        "R_ci": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "gyro_bias_rad_s": [0.01, 0.02, 0.03], "imu_to_camera_offset_ns": -5,
        "provenance": {"session_id": "fixture", "source": "analytic", "gyro_bias_source": "injected"},
    }


def calibration(record=None):
    return validate_calibration(calibration_record() if record is None else record,
                                width=101, height=81, status="synthetic")


class CalibrationTest(unittest.TestCase):
    def test_numeric_and_provenance_validation(self):
        self.assertEqual(calibration().imu_to_camera_offset_ns, -5)
        for name, value in (
            ("schema_version", True),
            ("K", [[0, 0, 50], [0, 80, 40], [0, 0, 1]]),
            ("K", [[80, 0, 50], [0, 80, 40], [0, 0, 0]]),
            ("K", [[-80, 0, 50], [0, 80, 40], [0, 0, 1]]),
            ("K", [[float("nan"), 0, 50], [0, 80, 40], [0, 0, 1]]),
            ("K", [[80, 0], [0, 80]]),
            ("R_ci", [[1, 0, 0], [0, 1, 0], [0, 0, -1]]),
            ("R_ci", [[1, 1, 0], [0, 1, 0], [0, 0, 1]]),
            ("image_size_px", [101, 0]),
            ("image_size_px", [101.0, 81]),
            ("gyro_bias_rad_s", [0, float("inf"), 0]),
            ("gyro_bias_rad_s", [0, 0]),
            ("imu_to_camera_offset_ns", 0.1),
            ("imu_to_camera_offset_ns", False),
            ("provenance", {}),
        ):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                calibration(calibration_record() | {name: value})

    def test_distortion_explicitly_requires_rectification(self):
        record = calibration_record() | {"D": [0.1, 0, 0, 0]}
        with self.assertRaisesRegex(ValueError, "rectified"):
            rotation_warp(calibration(record), IDENTITY, IDENTITY, zoom=1)
        with self.assertRaisesRegex(ValueError, "Distortion"):
            calibration(record | {"distortion_model": "rectified"})

    def test_measured_guard_preserves_dict_and_rejects_unprovenanced_input(self):
        record = calibration_record()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "calibration.json"
            path.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "measured calibration"):
                load_measured_calibration(path, width=101, height=81)
            record["status"] = "measured"
            path.write_text(json.dumps(record), encoding="utf-8")
            self.assertEqual(load_measured_calibration(path, width=101, height=81), record)
            del record["provenance"]
            path.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "provenance"):
                load_measured_calibration(path, width=101, height=81)


class SmoothingAndWarpTest(unittest.TestCase):
    def test_constant_orientation_short_clip_and_drain(self):
        smoother = OrientationSmoother(lookahead_frames=15, strength=0.5, queue_capacity=24)
        pose = from_rotation_vector([0, 0.1, 0])
        for quaternion in (pose, -pose, pose):
            self.assertIsNone(smoother.push(quaternion))
        results = list(smoother.drain())
        self.assertEqual([item.frame_id for item in results], [0, 1, 2])
        for item in results:
            np.testing.assert_allclose(to_rotation_matrix(item.smoothed), to_rotation_matrix(pose))
        self.assertEqual(list(smoother.drain()), [])
        with self.assertRaisesRegex(ValueError, "closed"):
            smoother.push(pose)

    def test_bounded_smoothing_retains_pan_and_attenuates_alternating_shake(self):
        for strength in (0, 0.5):
            smoother = OrientationSmoother(lookahead_frames=15, strength=strength, queue_capacity=24)
            times = np.arange(150)
            slow = 0.002 * times
            shake = 0.025 * (-1.0)**times
            results = []
            for angle in slow + shake:
                result = smoother.push(from_rotation_vector([0, 0, angle]))
                if result is not None:
                    results.append(result)
            results.extend(smoother.drain())
            self.assertEqual([result.frame_id for result in results], list(times))
            self.assertEqual(smoother.peak_pending, 16)
            q = np.array([result.smoothed for result in results])
            angles = 2 * np.arctan2(q[:, 3], q[:, 0])
            if strength == 0:
                np.testing.assert_allclose(angles, slow + shake, atol=1e-12)
            else:
                middle = slice(15, -15)
                np.testing.assert_allclose(angles[middle] - slow[middle],
                                           shake[middle]*(15/31), atol=1e-6)
                slope = np.polyfit(times[middle], angles[middle], 1)[0]
                self.assertAlmostEqual(slope, 0.002, delta=1e-5)

    def test_exact_identity_and_repeatable_cpu_output(self):
        frame = np.random.default_rng(22).integers(0, 256, (81, 101, 3), dtype=np.uint8)
        request = rotation_warp(calibration(), IDENTITY, IDENTITY, zoom=1)
        for _ in range(2):
            output, valid = warp_cpu(frame, request)
            np.testing.assert_array_equal(frame, output)
            self.assertTrue(valid.all())

    def test_known_projected_markers_and_inverse_direction(self):
        frame = np.zeros((81, 101), dtype=np.uint8)
        frame[40, 50] = 255
        frame[42, 55] = 255
        # A 90-degree roll about the centered principal point maps (x, y) to (-y, x).
        request = rotation_warp(calibration(), IDENTITY,
                                from_rotation_vector((0, 0, np.pi/2)), zoom=1)
        output, _ = warp_cpu(frame, request)
        self.assertEqual(output[40, 50], 255)
        self.assertEqual(output[45, 48], 255)
        # The center ray for a camera yaw projects x = cx + fx*tan(yaw).
        theta = np.arctan(10 / 80)
        request = rotation_warp(calibration(), IDENTITY, from_rotation_vector((0, theta, 0)), zoom=1)
        x, y, w = request.source_to_output @ [50, 40, 1]
        np.testing.assert_allclose([x/w, y/w], [60, 40], atol=1e-12)
        x, y, w = request.output_to_source @ [60, 40, 1]
        np.testing.assert_allclose([x/w, y/w], [50, 40], atol=1e-12)

    def test_center_zoom_and_invalid_area(self):
        centered = np.array([49.5, 39.5, 1])
        np.testing.assert_allclose(center_zoom((100, 80), 1.15) @ centered, centered)
        frame = np.full((81, 101), 255, dtype=np.uint8)
        request = WarpRequest((101, 81), np.array([[1, 0, 5.5], [0, 1, 0], [0, 0, 1]]))
        output, mask = warp_cpu(frame, request)
        self.assertFalse(mask[:, :6].any())
        self.assertFalse(output[:, :6].any())
        self.assertTrue(mask[:, 6:].all())
        np.testing.assert_array_equal(output[:, 6:], frame[:, 6:])
        self.assertEqual(cv2.countNonZero(np.uint8(~mask)), 6 * 81)
