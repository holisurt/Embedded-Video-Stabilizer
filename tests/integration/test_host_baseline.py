"""Host integration smoke tests. Image data are entirely synthetic."""

from importlib import import_module
from pathlib import Path
import unittest

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]


class HostBaselineTest(unittest.TestCase):
    def test_package_layout(self):
        for module in ("capture", "imu", "sync", "calibration", "stab", "gpu", "encode",
                       "evaluation", "ui"):
            with self.subTest(module=module):
                import_module(f"embedded_video_stabilizer.{module}")
        for directory in ("configs", "model/systemc", "tests/fixtures"):
            self.assertTrue((ROOT / directory).is_dir(), directory)

    def test_synthetic_perspective_warp_720p(self):
        image = np.zeros((720, 1280), dtype=np.uint8)
        image[120, 200] = 255
        identity = np.eye(3, dtype=np.float64)
        result = cv2.warpPerspective(image, identity, (1280, 720))
        np.testing.assert_array_equal(result, image)

        shift = identity.copy()
        shift[:2, 2] = (13, -7)
        result = cv2.warpPerspective(image, shift, (1280, 720), flags=cv2.INTER_NEAREST)
        expected = np.zeros_like(image)
        expected[113, 213] = 255
        np.testing.assert_array_equal(result, expected)
        print(f"Synthetic perspective warp 1280x720 using NumPy {np.__version__} "
              f"and OpenCV {cv2.__version__}")
