"""Synthetic checkerboard geometry for the C01 camera model and evidence tests."""

from unittest import TestCase

import cv2
import numpy as np

from scripts import c01_model as c01

K = np.array([[740., 0, 474.], [0, 744., 268.], [0, 0, 1.]])
D = np.array([-.095, .018, .0015, -.0009, -.004])
SQUARE_MM = 25.0
# Center u/v in pixels, target center depth in mm, Rodrigues components in degrees.
FIT_POSES = (
    (480, 270, 355, 0, 0, 0), (480, 270, 585, 2, -4, 5), (480, 270, 285, 0, 3, -5),
    (487, 263, 400, 2, 1, 23), (230, 152, 460, 0, 0, 0), (730, 152, 460, 0, 0, 0),
    (230, 389, 460, 0, 0, 0), (730, 389, 460, 0, 0, 0), (242, 158, 470, 0, 26, 2),
    (719, 159, 470, 0, -27, -2), (240, 369, 490, 23, 0, 1), (720, 380, 490, -24, 0, -1),
    (315, 258, 415, -4, 28, 1), (655, 278, 435, 4, -31, -1),
    (475, 184, 442, 28, 7, 1), (475, 348, 433, -28, -5, -1),
    (458, 252, 380, 22, 18, -14), (518, 280, 412, -23, -19, 18),
    (300, 274, 405, -7, 2, 7), (650, 268, 540, 5, 0, 9),
)
HOLDOUT_POSES = (
    (231, 150, 474, 15, 18, -3), (730, 150, 468, 16, -20, 2),
    (235, 389, 455, -16, 18, 0), (727, 390, 450, -17, -16, -3),
    (461, 273, 304, 0, 0, 9), (345, 266, 498, 4, -5, 25),
    (650, 246, 360, 18, -21, 8), (500, 292, 427, -25, 26, -16),
)


def project(points, pose):
    x, y, z, rx, ry, rz = pose
    rvec = np.radians([rx, ry, rz])
    rotation, _ = cv2.Rodrigues(rvec)
    center = np.array([100., 62.5, 0.])
    tvec = np.array([(x-K[0, 2])*z/K[0, 0], (y-K[1, 2])*z/K[1, 1], z]) - rotation @ center
    projection, _ = cv2.projectPoints(np.asarray(points, dtype=np.float64), rvec, tvec, K, D)
    return projection.reshape(-1, 2)


def views(poses, label, rng):
    points = c01.board_points(SQUARE_MM)
    return [c01.View(f"synthetic-{label}-{index}.png",
                     (project(points, pose) + rng.normal(0, .025, (len(points), 2))).astype(np.float32))
            for index, pose in enumerate(poses)]


def render(pose):
    """Draw a synthetic chart by projecting sampled distorted square edges."""
    width, height = c01.SIZE
    scale = 3
    image = np.full((scale * height, scale * width), 175, dtype=np.uint8)

    def polygon(left, top, right, bottom, value):
        # Sample each edge to preserve lens distortion on the rendered board.
        border = ([(x, top, 0) for x in np.linspace(left, right, 16, endpoint=False)]
                  + [(right, y, 0) for y in np.linspace(top, bottom, 16, endpoint=False)]
                  + [(x, bottom, 0) for x in np.linspace(right, left, 16, endpoint=False)]
                  + [(left, y, 0) for y in np.linspace(bottom, top, 16, endpoint=False)])
        xy = np.rint(scale * project(np.asarray(border) * SQUARE_MM, pose)).astype(np.int32)
        cv2.fillPoly(image, [xy], value)

    polygon(-1.6, -1.6, 9.6, 6.6, 246)
    for row in range(-1, 6):
        for col in range(-1, 9):
            if (row + col) % 2 == 0:
                polygon(col, row, col+1, row+1, 10)
    return cv2.cvtColor(cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA), cv2.COLOR_GRAY2BGR)


class C01ModelTest(TestCase):
    def test_synthetic_intrinsics_and_disjoint_holdout_corners(self):
        rng = np.random.default_rng(1601)
        training = views(FIT_POSES, "fit", rng)
        holdout = views(HOLDOUT_POSES, "holdout", rng)
        intrinsics, report = c01.fit(training, SQUARE_MM)
        self.assertEqual(report["failed_gates"], [], report)
        np.testing.assert_allclose(intrinsics["K"], K, atol=1, rtol=0)
        np.testing.assert_allclose(intrinsics["D"], D, atol=.02, rtol=0)
        validated = c01.validate(holdout, training, SQUARE_MM, intrinsics)
        self.assertEqual(validated["failed_gates"], [], validated)
        self.assertEqual(validated["scored_corners"], 8*27)
        self.assertLess(validated["rms_px"], .1)
        original = intrinsics["K"][0][0]
        intrinsics["K"][0][0] *= 1.08
        wrong_model = c01.validate(holdout, training, SQUARE_MM, intrinsics)
        self.assertIn("holdout reprojection RMS exceeds the overall or per-view gate", wrong_model["failed_gates"])
        intrinsics["K"][0][0] = original
        contaminated = c01.validate([training[0], *holdout[1:]], training, SQUARE_MM, intrinsics)
        self.assertIn("Holdout contains a near-duplicate view", contaminated["failed_gates"])

    def test_clustered_views_fail_coverage_and_diversity(self):
        rng = np.random.default_rng(1602)
        series = tuple((480+i*2, 270, 430+i*2, 5, i/4, 0) for i in range(c01.FIT_VIEWS))
        training = views(series, "clustered", rng)
        _, report = c01.fit(training, SQUARE_MM)
        self.assertIn("fit inner corners lack image grid or extreme-corner coverage", report["failed_gates"])
        self.assertIn("fit board normals lack signed tilt diversity on both axes", report["failed_gates"])

    def test_detection_and_board_coordinates(self):
        self.assertIsNone(c01.detect(np.zeros((540, 960, 3), dtype=np.uint8)))
        corners = c01.detect(render(FIT_POSES[0]))
        self.assertIsNotNone(corners)
        expected = project(c01.board_points(SQUARE_MM), FIT_POSES[0]).astype(np.float32)
        self.assertLess(c01.pose_distance(corners, expected), .6)
        np.testing.assert_array_equal(c01.board_points(SQUARE_MM)[[0, 1, 9]], [[0, 0, 0], [25, 0, 0], [0, 25, 0]])
        with self.assertRaises(ValueError):
            c01.board_points(float("nan"))
