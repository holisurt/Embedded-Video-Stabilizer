"""Deterministic synthetic SO(3) motion and independently projected checkerboard corners."""

from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from scripts import c01_model, c02_rotation as c02

# Synthetic truth is defined independently using OpenCV at 1 ms and observed at 5 ms.
R_CI = cv2.Rodrigues(np.array([.37, -.54, .31]))[0]
K = np.array([[764., 0., 480.], [0., 762., 270.], [0., 0., 1.]])
D = np.array([-.05, .02, .001, -.0007, -.01])


def fixture(offset_ns: int, phase: float = 0., *, single_axis: bool = False, epoch_ns: int = 0,
            duration_ms: int = 4200, frames: int | None = None):
    t = np.arange(duration_ms + 1) * .001
    rates = np.column_stack((
        .64 * np.sin(2 * np.pi * .84 * t + phase) + .22 * np.sin(2 * np.pi * 1.91 * t),
        .53 * np.cos(2 * np.pi * 1.13 * t + phase) + .21 * np.sin(2 * np.pi * 2.21 * t),
        .59 * np.sin(2 * np.pi * .69 * t - phase) + .3 * np.cos(2 * np.pi * 1.58 * t),
    ))
    if single_axis:
        rates[:, 1:] = 0
    truth = [np.eye(3)]
    for w in .5 * (rates[1:] + rates[:-1]):
        truth.append(cv2.Rodrigues(-w * .001)[0] @ truth[-1])
    if frames is None:
        frames = int((duration_ms - 175) / 33.3333)
    camera_ms = 100 + np.rint(np.arange(frames) * (1000 / 30)).astype(int)
    pose = R_CI @ np.asarray(truth)[camera_ms - offset_ns // 1_000_000]
    motion = c02.Motion(camera_ms[:-1] * 1_000_000 + epoch_ns, camera_ms[1:] * 1_000_000 + epoch_ns,
                        pose[1:] @ pose[:-1].swapaxes(-1, -2))
    return motion, (np.arange(len(t)) * 1_000_000 + epoch_ns)[::5], rates[::5]


class C02RotationTest(TestCase):
    def test_known_three_axis_alignment_with_both_offset_signs_and_repeatability(self):
        for offset in (-7_000_000, 9_000_000):
            with self.subTest(offset=offset):
                takes = tuple(c02.prepare(*fixture(offset, phase, epoch_ns=epoch))
                              for phase, epoch in ((.2, 2_000_000_000), (1.1, 18_000_000_000)))
                candidate, report = c02.fit(takes)
                self.assertEqual(report["failed_gates"], [])
                self.assertEqual(candidate["offset_ns"], offset)
                self.assertLess(float(np.degrees(c02.rotation_angle(np.asarray(candidate["R_CI"]) @ R_CI.T))), .12)
                self.assertLess(report["joint"]["rotation_rms_deg"], .01)
                self.assertGreater(report["repeat_rotation_deg"], 0)
                self.assertEqual(len(report["joint"]["curve"]), len(c02.OFFSETS_NS))
                held_out = c02.prepare(*fixture(offset, 2., epoch_ns=500_000_000))
                self.assertEqual(c02.validate(held_out, np.array(candidate["R_CI"]), offset)["failed_gates"], [])
                self.assertIn("Independent timing diagnostic differs from frozen offset",
                              c02.validate(held_out, R_CI, -offset)["failed_gates"])
                self.assertTrue(c02.validate(held_out, R_CI.T, offset)["failed_gates"])

    def test_single_axis_gap_bad_clock_order_and_handedness(self):
        with self.assertRaisesRegex(ValueError, "Insufficient three-axis excitation"):
            c02.prepare(*fixture(-7_000_000, single_axis=True))
        motion, times, rates = fixture(-7_000_000)
        keep = np.arange(len(times)) != len(times)//2
        with self.assertRaisesRegex(ValueError, "IMU gap"):
            c02.prepare(motion, times[keep], rates[keep])
        with self.assertRaisesRegex(ValueError, "increase strictly"):
            c02.prepare(motion, times[::-1], rates)
        left_handed = c02.prepare(motion, times, rates * np.array([-1, 1, 1]))
        candidate, report = c02.fit((left_handed, left_handed))
        self.assertAlmostEqual(np.linalg.det(candidate["R_CI"]), 1., places=9)
        self.assertTrue(report["failed_gates"])

    def test_corner_order_flip_is_resolved_without_inserting_a_half_turn(self):
        board = c01_model.board_points(18.4)
        frames = np.broadcast_to(np.uint8(0), (16, 540, 960, 3))
        times = tuple(1_000_000_000 + i * 33_333_333 for i in range(len(frames)))
        poses, images = [], []
        for index in range(len(frames)):
            rvec = np.array([.20 + .008 * index, -.19 + .01 * index, -.1 + .006 * index])
            poses.append(cv2.Rodrigues(rvec)[0])
            corners = cv2.projectPoints(board, rvec, np.array([-70., -47., 340.]), K, D)[0].reshape(-1, 2)
            images.append(corners[::-1] if index in (1, 4, 8, 9, 13) else corners)
        intrinsics = {"K": K.tolist(), "D": D.tolist(), "board": {"square_mm": 18.4}}
        with patch.object(c01_model, "detect", side_effect=images):
            motion, diagnostics = c02.track(frames, times, intrinsics)
        expected = np.asarray(poses[1:]) @ np.asarray(poses[:-1]).swapaxes(-1, -2)
        np.testing.assert_allclose(motion.visual_rotation, expected, atol=3e-6, rtol=0)
        self.assertEqual(diagnostics["reversed_corner_orders"], 5)
        with patch.object(c01_model, "detect", side_effect=[*images[:4], *([None] * 12)]):
            with self.assertRaisesRegex(ValueError, "pose continuity lost"):
                c02.track(frames, times, intrinsics)
