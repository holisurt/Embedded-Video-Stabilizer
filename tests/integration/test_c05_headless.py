"""Verify C05 replay boundaries and guards without opening any hardware."""

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from embedded_video_stabilizer import c03, c03_fixture, day3
from embedded_video_stabilizer.calibration import load_calibration
from embedded_video_stabilizer.recording import frame_pts_ns
from embedded_video_stabilizer.replay_prefetch import DecodedReplayFrame
from embedded_video_stabilizer.stab.smoothing import OrientationSmoother
from scripts import day3c_headless as c05


class C05ReplayTest(TestCase):
    def test_paced_lineage_and_clipped_windows(self):
        class Clock:
            ns = 12_000_000_000

            def sleep(self, seconds):
                self.ns += round(seconds * 1e9)

        clock = Clock()
        angles = np.linspace(0, .8, 40)
        poses = np.column_stack((np.cos(angles), np.sin(angles), np.zeros((40, 2))))
        smoother = OrientationSmoother(lookahead_frames=15, strength=1., queue_capacity=16)
        offline = [p for q in poses if (p := smoother.push(q)) is not None]
        offline.extend(smoother.drain())
        frames = [DecodedReplayFrame(np.full((1, 1, 4), i, np.uint8), 0, 0) for i in range(len(poses))]
        recorded = []

        def emit(frame, plan, ready_ns, ready_id, smoothing_ns, phase):
            i = len(recorded)
            assert frame.frame_id == plan.frame_id == i == frame.pixels[0, 0, 0]
            assert frame.admitted_ns == frame.deadline_ns == 12_000_000_000 + frame_pts_ns(i, 30)
            assert ready_ns == 12_000_000_000 + frame_pts_ns(min(i + 15, 39), 30)
            assert ready_id == min(i + 15, 39)
            np.testing.assert_allclose(plan.smoothed, offline[i].smoothed, atol=1e-12)
            recorded.append(phase)

        with patch.object(c05, "perf_counter_ns", lambda: clock.ns), patch.object(c05, "sleep", clock.sleep):
            totals = c05.pace(frames, poses, emit)
        assert recorded == ["startup"] * 15 + ["steady"] * 10 + ["eof_drain"] * 15
        assert totals["inputs"] == totals["outputs"] == 40
        assert totals["eof_drained_frames"] == 15
        assert totals["lookahead_peak"] == totals["pose_queue_peak"] == 16


    def test_replay_rejects_missing_and_extra_frames(self):
        frame = DecodedReplayFrame(np.zeros((1, 1, 4), dtype=np.uint8), 0, 0)
        for extra in (False, True):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "extra|EOF"):
                c05.pace([frame] * (2 if extra else 0), [(1, 0, 0, 0)], lambda *_: None)


    def test_unapproved_reference_blocked_before_opening_any_device(self):
        with (patch.object(c05.day3c_gpu, "verify_c03", return_value="unapproved"),
              self.assertRaisesRegex(ValueError, "exact sealed host C03")):
            c05.run(Path("reference"), Path("parity"), Path("library"), Path("output"))


    def test_packed_rectification_preserves_c03_color_and_black_border(self):
        size = (320, 180)
        with TemporaryDirectory() as work:
            fixture = Path(work) / "fixture"
            c03_fixture.generate_fixture(fixture, scenario="xyz", size=size, fps=30,
                                         seconds=1, seed=16, offset_ns=7_250_000)
            calibration = load_calibration(fixture / "calibration.json", width=size[0], height=size[1],
                                           status="synthetic")
        # Exercise pixels completely outside the input as well as the partial border.
        calibration = replace(calibration, D=(.2, 0., 0., 0., 0.))
        rectifier = c03.Rectifier(calibration)
        self.assertTrue(np.any(rectifier.support == 0))
        original = np.random.default_rng(9).integers(0, 256, (*size[::-1], 3), dtype=np.uint8)
        packed = cv2.cvtColor(original, cv2.COLOR_BGR2BGRA)
        np.testing.assert_array_equal(c05.UploadRectifier(rectifier).apply(packed)[..., :3],
                                      rectifier.apply(original))

    def test_rejects_pts_drift_and_keeps_failed_evidence(self):
        records = [{"frame_id": 0, "output_index": 0, "input_pts_ns": 0},
                   {"frame_id": 1, "output_index": 1, "input_pts_ns": 33_333_333}]
        c05.verify_output_pts(records, [0, 33_333_333])
        with TemporaryDirectory() as work:
            target = Path(work) / "fresh"
            with c05.sealed_evidence(target):
                c05.verify_output_pts(records, [0, 33_333_334])
            self.assertIn("differs from the source", (target / "failure.log").read_text())
            self.assertEqual((target / "SHA256SUMS").read_text(), day3.evidence_manifest(target))
