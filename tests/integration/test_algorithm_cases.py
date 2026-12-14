"""Independent physical-rate/geometry checks for deterministic synthetic motion."""

import unittest

from scripts.evaluate_day2x_algorithms import CASES, REFERENCE, evaluate, fixture


class AnalyticReplayCases(unittest.TestCase):
    def test_noncommuting_and_irregular_imu_with_both_clock_offset_signs(self):
        for case in (CASES[2], CASES[5], CASES[6]):
            with self.subTest(case=case.name):
                result = evaluate(case, REFERENCE, render=True)
                self.assertEqual(result["frame_count"], case.frames)
                self.assertLess(result["orientation_error_max_deg"], 0.06)
                self.assertGreater(result["marker_reduction_pct"], 25)

    def test_short_clip_and_border_beyond_the_crop_margin(self):
        short = evaluate(CASES[-1], REFERENCE, render=True)
        self.assertEqual(short["frame_count"], 2)
        abrupt = evaluate(CASES[-2], (15, 0.5, 1.05), render=True)
        self.assertGreater(abrupt["max_invalid_fraction"], 0)

    def test_timestamp_gap_from_missing_observation_rejected(self):
        with self.assertRaisesRegex(ValueError, "gap"):
            fixture(CASES[3], missing=True)
