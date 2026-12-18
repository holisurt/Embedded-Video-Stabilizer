"""Synthetic validation for the live experimental XYZ timing and panel contract."""

import unittest

import numpy as np

from embedded_video_stabilizer.calibration import Calibration, CalibrationProvenance
from embedded_video_stabilizer.imu import GyroBias, GyroSample, GyroSeries
from embedded_video_stabilizer.roll_stream import RollFrame
from embedded_video_stabilizer.stab.orientation import integrate_gyro, rotation_matrix, to_rotation_matrix
from embedded_video_stabilizer.sync import ClockAlignment, ClockDomain, TimestampQuality
from scripts.experimental_xyz import make_stream, stamp_panel, visible_ids


class ExperimentalXYZTest(unittest.TestCase):
    def setUp(self):
        self.matrix = rotation_matrix([[0, 0, 1], [1, 0, 0], [0, 1, 0]])
        self.bias = GyroBias((.02, -.01, .03), "synthetic fixture")
        self.cal = Calibration((96, 54), np.array([[85., 0., 47.5], [0., 85., 26.5], [0., 0., 1.]]),
                               (0.,)*5, "rectified", self.matrix, self.bias, 23_000_000, "experimental",
                               CalibrationProvenance("fixture", "synthetic", "fixture"), None)
        self.pixels = np.zeros((54, 96, 4), np.uint8)

    def test_full_axis_pose_matches_reference_and_signed_clock(self):
        result = []
        stream = make_stream(self.cal, result.append)
        imu_ns = 100_000_000 + np.arange(130) * 5_000_000
        rates = np.tile([.4, -.05, .08], (len(imu_ns), 1))
        rates[45:] = [-.1, .37, -.2]
        rates[90:] = [.17, .14, .45]
        camera_ns = [int(t)+self.cal.imu_to_camera_offset_ns+2_500_000 for t in imu_ns[4:125:6]]
        for i, stamp in enumerate(camera_ns):
            stream.push_frame(RollFrame(i, stamp, stamp+7_000_000, self.pixels))
            # Interleave the inputs so camera-time right-hand support arrives
            # after the camera observation.
            while stream.imu_received < 130:
                j = stream.imu_received
                stream.push_imu(j, int(imu_ns[j]), rates[j])
                if imu_ns[j]+self.cal.imu_to_camera_offset_ns > stamp:
                    break
        stream.finish()

        imu_clock = ClockDomain("imu", "synthetic", "fixture", 0, "readiness", TimestampQuality.SYNTHETIC)
        camera_clock = ClockDomain("camera", "synthetic", "fixture", 0, "sensor", TimestampQuality.SYNTHETIC)
        gyro = GyroSeries(imu_clock, tuple(GyroSample(i, int(t), tuple(rate))
                                         for i, (t, rate) in enumerate(zip(imu_ns, rates))), 9_999_999)
        reference = integrate_gyro(gyro, ClockAlignment(imu_clock, camera_clock, 23_000_000),
                                   R_ci=self.matrix, bias=self.bias).at(camera_ns, clock=camera_clock, max_gap_ns=40_000_000)
        self.assertEqual([item.frame.frame_id for item in result], list(range(len(camera_ns))))
        self.assertTrue(all(item.status == "stabilized" for item in result))
        self.assertEqual(result[0].lookahead_sensor_ns, camera_ns[15])
        for decision, pose in zip(result, reference.quaternions, strict=True):
            np.testing.assert_allclose(to_rotation_matrix(decision.pose.measured), to_rotation_matrix(pose), atol=1e-8)

    def test_gap_invalid_and_synchronized_on_raster_markers(self):
        decisions = []
        stream = make_stream(self.cal, decisions.append)
        for i, ns in enumerate((0, 5_000_000, 15_000_000, 20_000_000)):
            stream.push_imu(i, ns, [0., 0., 0.])
        stream.push_frame(RollFrame(0, 32_000_000, 38_000_000, self.pixels))
        stream.finish()
        self.assertEqual([(d.status, d.reason) for d in decisions], [("invalid", "imu_discontinuity")])
        panels = np.zeros((540, 1920, 4), dtype=np.uint8)
        stamp_panel(panels[:, :960], "RAW", 419)
        stamp_panel(panels[:, 960:], "STABILIZED", 419)
        self.assertEqual(visible_ids(panels), [419, 419])
