"""Synthetic oracles for the experimental roll-only path."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from embedded_video_stabilizer import temporary_rig as rig
from embedded_video_stabilizer.recording import software_writer, write_json


class TemporaryRigTest(TestCase):
    def test_sections_reject_ten_ms_and_duplicate_times(self):
        self.assertEqual(rig.imu_sections([0, 5_000_000, 15_000_000, 20_000_000], ["queued"]*4), ((0, 2), (2, 4)))
        with self.assertRaisesRegex(ValueError, "strictly increasing"):
            rig.imu_sections([0, 5, 5], ["queued"]*3)

    def test_fit_then_separate_video_and_compare(self):
        cv2.setNumThreads(1)
        rng = np.random.default_rng(16)
        origin = 7_000_000_000_000
        axis = np.array([0.31, -0.49, 0.81])
        axis /= np.linalg.norm(axis)
        bias = np.array([0.01, -0.02, 0.03])
        offset = 37_000_000
        size = (320, 180)
        fps = 30
        duration = 5
        count = duration*fps
        dt = np.arange(count)/fps
        frame_ns = tuple(origin + int(round(t*1e9)) for t in dt)
        imu_ns = tuple(range(origin-500_000_000, origin+5_500_000_000, 5_000_000))
        sample_time = (np.array(imu_ns)+offset-origin)*1e-9

        def angle(t):
            return 0.09*np.sin(2*np.pi*1.25*t) + 0.025*np.sin(2*np.pi*0.72*t)

        rate = 0.09*2*np.pi*1.25*np.cos(2*np.pi*1.25*sample_time) + 0.025*2*np.pi*0.72*np.cos(2*np.pi*0.72*sample_time)
        measured = -np.r_[np.nan, np.diff(angle(dt))]
        rates = bias + rate[:, None]*axis

        with TemporaryDirectory() as directory, patch.object(rig, "SIZE", size):
            root = Path(directory)
            for kind in ("calibration", "evaluation"):
                (root/kind).mkdir()
                (root/kind/"frames.csv").write_text("scaler_crop\nfixed\n")
            def take(kind):
                return rig.Take(root/kind, {"session": kind, "rotate_degrees": 180,
                                           "camera": {"main": "XRGB8888", "sensor": "fixture"}},
                                frame_ns, imu_ns, rates, ((0, len(imu_ns)),), bias)

            source = take("calibration")
            provisional = rig.estimate_roll(source, measured)
            self.assertLessEqual(abs(provisional["offset_ns"]-offset), 2_000_000)
            np.testing.assert_allclose(provisional["axis_in_imu"], axis, atol=1e-6)
            write_json(root/"fit.json", provisional)
            reference = rng.integers(0, 256, (size[1], size[0], 3), dtype=np.uint8)
            reference = cv2.GaussianBlur(reference, (3, 3), 0)
            with software_writer(root/"evaluation"/"raw.mp4", fps, size) as writer:
                for value in angle(dt):
                    transform = cv2.getRotationMatrix2D(((size[0]-1)/2, (size[1]-1)/2), np.rad2deg(value), 1)
                    writer.write(cv2.warpAffine(reference, transform, size, borderMode=cv2.BORDER_REFLECT))
            with patch.object(rig, "read_take", return_value=take("evaluation")):
                report = rig.evaluate(root/"evaluation", root/"fit.json", root/"result")
            self.assertEqual(report["acceptance"], "PASS")
            self.assertEqual(report["decoded_pairs_and_comparison"], count)
            self.assertGreater(report["rotation_reduction_fraction"], 0.35)
            self.assertEqual(report["excluded_outside_continuous_imu_section"], 0)
            with patch.object(rig, "read_take", return_value=source):
                with self.assertRaisesRegex(ValueError, "separate compatible"):
                    rig.evaluate(root/"calibration", root/"fit.json", root/"rejected")
