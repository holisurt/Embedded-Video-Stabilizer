"""Deterministic synthetic arrival, timing and fault fixtures for streaming roll."""

from math import atan2
from unittest import TestCase

import numpy as np

from embedded_video_stabilizer.roll_stream import RollFrame, RollStream
from embedded_video_stabilizer.stab.orientation import to_rotation_matrix

START_NS = 1_000_000_000
MS = 1_000_000
PIXELS = np.zeros((12, 16, 3), dtype=np.uint8)


def frame(index: int, tick_ms: int) -> RollFrame:
    t = START_NS + tick_ms*MS
    return RollFrame(index, t, t+MS, PIXELS)


def z_angle(decision) -> float:
    rotation = to_rotation_matrix(decision.pose.measured)
    return atan2(rotation[1, 0], rotation[0, 0])


class RollStreamTest(TestCase):
    def stream(self, **settings):
        decisions = []
        stream = RollStream((16, 12), [0., 1., 0.], [0., .2, 0.], settings.pop("offset_ns", 0),
                            decisions.append, **settings)
        return stream, decisions

    def test_signed_offset_waits_for_right_support_and_roll_sign(self):
        for offset_ms in (-3, 3):
            with self.subTest(offset_ms=offset_ms):
                stream, emitted = self.stream(lookahead=0, offset_ns=offset_ms*MS)
                stream.push_imu(0, START_NS, [0., 1.2, 0.])
                stream.push_frame(frame(0, 2+offset_ms))
                self.assertEqual(emitted, [])
                stream.push_imu(1, START_NS+4*MS, [0., 1.2, 0.])
                self.assertEqual(emitted[0].status, "stabilized")
                self.assertAlmostEqual(z_angle(emitted[0]), -.002)
                self.assertAlmostEqual(emitted[0].request.source_to_output[0, 1], 0)
                stream.finish()

    def test_stationary_and_symmetric_startup_and_tail(self):
        stream, emitted = self.stream(lookahead=2)
        for index in range(7):
            stream.push_frame(frame(index, index*4))
        stream.push_imu(0, START_NS, [0., .2, 0.])
        self.assertFalse(emitted)
        for index in range(1, 7):
            stream.push_imu(index, START_NS+index*4*MS, [0., .2, 0.])
        self.assertEqual([x.frame.frame_id for x in emitted], list(range(5)))
        stream.finish()
        stream.finish()
        self.assertEqual([x.frame.frame_id for x in emitted], list(range(7)))
        for decision in emitted:
            self.assertEqual(decision.status, "stabilized")
            np.testing.assert_array_equal(decision.pose.measured, [1., 0., 0., 0.])
            np.testing.assert_allclose(decision.request.source_to_output, stream.geometry.zoom, rtol=0, atol=1e-12)

    def test_roll_warp_direction_at_clipped_startup(self):
        stream, emitted = self.stream(lookahead=1)
        for index in range(2):
            stream.push_frame(frame(index, index*4))
            stream.push_imu(index, START_NS+index*4*MS, [0., 1.2, 0.])
        stream.finish()
        warp = emitted[0].request.source_to_output
        self.assertAlmostEqual(atan2(warp[1, 0], warp[0, 0]), -.0017)

    def test_exact_10ms_gap_restarts_pose_and_smoothing(self):
        stream, emitted = self.stream(lookahead=2)
        for index, tick in enumerate((2, 4, 8, 14, 16)):
            stream.push_frame(frame(index, tick))
        for index, tick in enumerate((0, 4, 14, 18)):
            stream.push_imu(index, START_NS+tick*MS, [0., 1.2, 0.])
        stream.finish()
        self.assertEqual([d.status for d in emitted], ["stabilized", "stabilized", "invalid", "stabilized", "stabilized"])
        self.assertEqual(emitted[2].reason, "imu_discontinuity")
        self.assertAlmostEqual(z_angle(emitted[0]), -.002)
        self.assertAlmostEqual(z_angle(emitted[1]), -.004)
        self.assertAlmostEqual(z_angle(emitted[3]), 0.)
        self.assertAlmostEqual(z_angle(emitted[4]), -.002)
        self.assertEqual(emitted[3].pose.frame_id, 0)
        self.assertEqual(stream.summary()["imu_intervals_at_or_above_10ms"], 1)

    def test_invalid_and_missing_imu_observations_split_support(self):
        stream, emitted = self.stream(lookahead=0)
        for i, tick in enumerate((2, 8, 12, 18)):
            stream.push_frame(frame(i, tick))
        for sample_id, tick, valid in ((0, 0, True), (1, 4, True), (2, 8, False),
                                       (3, 12, True), (5, 16, True), (6, 20, True)):
            stream.push_imu(sample_id, START_NS+tick*MS, [0., 1.2, 0.], valid=valid)
        stream.finish()
        self.assertEqual([d.status for d in emitted], ["stabilized", "invalid", "invalid", "stabilized"])
        self.assertEqual(stream.imu_invalid, 1)
        self.assertEqual(stream.imu_missing_ids, 1)

    def test_bursts_and_overflow_account_every_frame(self):
        stream, emitted = self.stream(lookahead=2, frame_capacity=3)
        for index, tick in enumerate((1, 2, 3, 4, 5)):
            stream.push_frame(frame(index, tick))
        for index, tick in enumerate((0, 4, 8)):
            stream.push_imu(index, START_NS+tick*MS, [0., 1.2, 0.])
        stream.finish()
        self.assertEqual([(d.frame.frame_id, d.status) for d in emitted],
                         [(3, "dropped"), (4, "dropped"), (0, "stabilized"),
                          (1, "stabilized"), (2, "stabilized")])
        self.assertEqual(stream.peak_frames, 3)
        self.assertEqual(sum(stream.counts.values()), stream.frames_received)

    def test_delayed_camera_and_end_of_input_are_explicit(self):
        stream, emitted = self.stream(lookahead=1, imu_capacity=4)
        for index in range(9):
            stream.push_imu(index, START_NS+index*4*MS, [0., 1.2, 0.])
        for index, tick in enumerate((1, 26, 30, 34)):
            stream.push_frame(frame(index, tick))
        stream.finish()
        self.assertEqual([(d.status, d.reason) for d in emitted],
                         [("invalid", "imu_history_expired"), ("stabilized", ""),
                          ("stabilized", ""), ("invalid", "no_future_imu_support")])
        self.assertAlmostEqual(z_angle(emitted[1]), -.026)
        with self.assertRaisesRegex(ValueError, "closed"):
            stream.push_frame(frame(4, 40))

    def test_leading_frame_and_nonmonotonic_inputs(self):
        stream, emitted = self.stream(lookahead=0)
        stream.push_frame(frame(0, 0))
        stream.push_imu(0, START_NS+MS, [0., 1.2, 0.])
        self.assertEqual(emitted[0].reason, "before_imu_support")
        with self.assertRaisesRegex(ValueError, "strictly increase"):
            stream.push_imu(1, START_NS+MS, [0., 1.2, 0.])
        with self.assertRaisesRegex(ValueError, "strictly increase"):
            stream.push_frame(frame(1, 0))

    def test_long_stream_keeps_fixed_pixel_pose_and_smoothing_capacity(self):
        emitted = 0

        def count(decision):
            nonlocal emitted
            self.assertEqual(decision.status, "stabilized")
            emitted += 1

        stream = RollStream((16, 12), [0., 1., 0.], [0., .2, 0.], 0, count)
        for sample in range(2_401):
            stream.push_imu(sample, START_NS+sample*4*MS, [0., .2, 0.])
            if sample % 8 == 0:
                stream.push_frame(frame(sample//8, sample*4))
        stream.finish()
        self.assertEqual(emitted, 301)
        self.assertEqual(stream.peak_frames, 16)
        self.assertEqual(stream.peak_imu, 192)
        self.assertFalse(stream.waiting or stream.associated)
