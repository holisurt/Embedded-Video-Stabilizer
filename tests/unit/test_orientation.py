"""Synthetic and analytic checks for Day 1 timing and rotation conventions."""

import unittest

import numpy as np

from embedded_video_stabilizer.imu import GyroBias, GyroSample, GyroSeries, estimate_stationary_bias
from embedded_video_stabilizer.stab.orientation import (
    from_rotation_vector, integrate_gyro, inverse, multiply, normalize, slerp, to_rotation_matrix,
)
from embedded_video_stabilizer.sync import (
    ClockAlignment, ClockDomain, DataStatus, FrameTimestamp, TimestampQuality,
    estimate_offset_ns, frame_times, interpolate,
)

NS = 1_000_000_000
ORIGIN = 9_000_000_000_000_000_000
IMU = ClockDomain("imu", "synthetic", "scalar fixture", ORIGIN, "sample", TimestampQuality.SYNTHETIC)
CAM = ClockDomain("camera", "synthetic", "scalar fixture", ORIGIN, "frame", TimestampQuality.SYNTHETIC)
BIAS = GyroBias((0, 0, 0), "analytic fixture")
IDENTITY = np.eye(3)
# Active -90 degree world-to-camera matrices, derived by mapping basis vectors.
RX = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]])
RY = np.array([[0, 0, -1], [0, 1, 0], [1, 0, 0]])
RZ = np.array([[0, 1, 0], [-1, 0, 0], [0, 0, 1]])


def series(times, rates, *, limit=NS):
    return GyroSeries(
        IMU, tuple(GyroSample(i, ORIGIN + t, tuple(r)) for i, (t, r) in enumerate(zip(times, rates))),
        limit,
    )


class OrientationTest(unittest.TestCase):
    def integrate(self, times, rates, *, bias=BIAS, axes=IDENTITY, offset=0):
        return integrate_gyro(series(times, rates), ClockAlignment(IMU, CAM, offset),
                              R_ci=axes, bias=bias)

    def test_constant_rate_all_axes_and_zero_motion(self):
        for axis, expected in zip(np.vstack((np.eye(3), np.zeros(3))), (RX, RY, RZ, IDENTITY)):
            with self.subTest(axis=axis):
                pose = self.integrate((0, NS), [axis * np.pi / 2] * 2)
                np.testing.assert_allclose(to_rotation_matrix(pose.quaternions[-1]), expected, atol=1e-12)

    def test_stationary_bias_and_nonidentity_extrinsics(self):
        bias = (0.1, -0.2, 0.3)
        samples = series((0, 10, 20), [bias] * 3)
        estimate = estimate_stationary_bias(samples.samples, provenance="known still fixture",
                                            max_std_rad_s=1e-5)
        np.testing.assert_allclose(estimate.omega_rad_s, bias)
        stationary = self.integrate((0, NS), [bias] * 2, bias=estimate)
        np.testing.assert_allclose(stationary.quaternions[-1], [1, 0, 0, 0], atol=1e-12)
        rates = np.array(bias) + [np.pi / 2, 0, 0]
        pose = self.integrate((0, NS), [rates] * 2, bias=estimate, axes=RZ.T)
        np.testing.assert_allclose(to_rotation_matrix(pose.quaternions[-1]), RY, atol=1e-12)
        with self.assertRaisesRegex(ValueError, "noise threshold"):
            estimate_stationary_bias(series((0, 10), [(0, 1, 0), (1, 0, 0)]).samples,
                                     provenance="moving fixture", max_std_rad_s=0.1)

    def test_noncommuting_left_multiplication(self):
        pose = self.integrate((0, NS, 2*NS), [(np.pi, 0, 0), (0, 0, 0), (0, np.pi, 0)])
        expected = [[0, 1, 0], [0, 0, 1], [1, 0, 0]]
        np.testing.assert_allclose(to_rotation_matrix(pose.quaternions[-1]), expected, atol=1e-12)

    def test_irregular_large_origin_and_frame_resampling(self):
        times = (0, 3, 19, 57)
        omega = np.pi * NS / (2 * times[-1])
        for offset in (-23, 41):
            with self.subTest(offset=offset):
                pose = self.integrate(times, [(0, 0, omega)] * len(times), offset=offset)
                self.assertEqual(pose.timestamps_ns, tuple(ORIGIN + offset + t for t in times))
                result = pose.at((ORIGIN + offset + 11,), clock=CAM, max_gap_ns=100)
                angle = -np.pi * 11 / 114
                np.testing.assert_allclose(result.quaternions[0],
                                           [np.cos(angle/2), 0, 0, np.sin(angle/2)], atol=1e-12)
                with self.assertRaisesRegex(ValueError, "coverage"):
                    pose.at((ORIGIN + offset - 1,), clock=CAM, max_gap_ns=100)
                with self.assertRaisesRegex(ValueError, "clock domain"):
                    pose.at((ORIGIN + offset + 11,), clock=IMU, max_gap_ns=100)

    def test_norm_continuity_through_full_turns_and_inverse(self):
        pose = self.integrate(range(0, 21*NS, NS), [(0, 0, np.pi/2)] * 21)
        np.testing.assert_allclose(np.linalg.norm(pose.quaternions, axis=1), 1, atol=1e-12)
        self.assertTrue(np.all(np.sum(pose.quaternions[1:] * pose.quaternions[:-1], axis=1) >= 0))
        q = 3 * pose.quaternions[1]
        np.testing.assert_allclose(multiply(q, inverse(q)), [1, 0, 0, 0], atol=1e-12)

    def test_slerp_endpoints_midpoint_near_identical_and_antipodal(self):
        a = np.array([1, 0, 0, 0])
        b = np.array([0, 0, 0, 1])
        np.testing.assert_allclose(slerp(a, b, 0), a)
        np.testing.assert_allclose(slerp(a, b, 1), b)
        np.testing.assert_allclose(slerp(a, b, 0.5), np.sqrt(0.5) * (a + b))
        np.testing.assert_allclose(slerp(b, -b, 0.5), b)
        near = from_rotation_vector((1e-8, 0, 0))
        np.testing.assert_allclose(slerp(a, near, 0.5), [1, 2.5e-9, 0, 0], atol=1e-12)
        for bad in ([0, 0, 0, 0], [1, np.nan, 0, 0], [1, 0, 0]):
            with self.assertRaises(ValueError):
                normalize(bad)


class TimingTest(unittest.TestCase):
    def test_malformed_duplicate_reversed_and_missing_timestamps(self):
        for times in ((0, 0), (2, 1), (0, 2.5), (0, 101)):
            with self.subTest(times=times), self.assertRaises(ValueError):
                series(times, [(0, 0, 0)] * 2, limit=100)
        with self.assertRaisesRegex(ValueError, "IDs"):
            GyroSeries(IMU, (GyroSample(0, 0, (0, 0, 0)), GyroSample(2, 5, (0, 0, 0))), 10)
        with self.assertRaisesRegex(ValueError, "finite"):
            series((0, 2), [(0, 0, 0), (0, np.inf, 0)])
        with self.assertRaisesRegex(ValueError, "OK status"):
            frame_times([FrameTimestamp(0, 0, 0, DataStatus.GAP)], max_gap_ns=50)

    def test_clock_and_interpolation_guards(self):
        different = ClockDomain("camera", "boottime", "boot", 0, "read", TimestampQuality.HOST_POLL)
        with self.assertRaisesRegex(ValueError, "comparable"):
            ClockAlignment(IMU, different, 20)
        np.testing.assert_equal(interpolate([ORIGIN, ORIGIN+5], [0, 10],
                                            [ORIGIN, ORIGIN+1, ORIGIN+5], max_gap_ns=5), [0, 2, 10])
        with self.assertRaisesRegex(ValueError, "coverage"):
            interpolate([0, 10], [0, 1], [11], max_gap_ns=10)
        with self.assertRaisesRegex(ValueError, "gap"):
            interpolate([0, 11], [0, 1], [5], max_gap_ns=10)
        with self.assertRaisesRegex(ValueError, "integer"):
            interpolate([0, True], [0, 1], [0], max_gap_ns=10)

    def test_signed_offset_recovery(self):
        it = np.arange(0, 1200, 5, dtype=np.int64)
        ct = np.arange(80, 1120, 13, dtype=np.int64)
        def waveform(ms):
            return np.sin(0.04*ms) + 0.4*np.cos(0.00017*ms**2)
        for offset in (-35, 25):
            with self.subTest(offset=offset):
                estimate = estimate_offset_ns(
                    ORIGIN + it, waveform(it), ORIGIN + ct, waveform(ct - offset),
                    range(-60, 61, 5), imu_max_gap_ns=5, camera_max_gap_ns=13,
                )
                self.assertEqual(estimate, offset)
                self.assertEqual(ClockAlignment(IMU, CAM, offset).to_camera(100), 100 + offset)

    def test_offset_rejects_insufficient_low_motion_and_aliases(self):
        t = np.arange(200)
        kwargs = dict(imu_max_gap_ns=1, camera_max_gap_ns=1)
        with self.assertRaisesRegex(ValueError, "overlap"):
            estimate_offset_ns(t, t, t+1000, t, range(-10, 11), **kwargs)
        with self.assertRaisesRegex(ValueError, "Low-motion"):
            estimate_offset_ns(t, t, t, np.zeros(len(t)), range(-10, 11), **kwargs)
        periodic = np.sin(t * np.pi / 5)
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            estimate_offset_ns(t, periodic, t, periodic, range(-15, 16), **kwargs)


if __name__ == "__main__":
    unittest.main()
