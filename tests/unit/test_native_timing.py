"""Deterministic native timing and fail-closed qualification tests."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from embedded_video_stabilizer import day3, live_roll, native_timing as timing, temporary_rig as roll
from embedded_video_stabilizer.recording import frame_pts_ns, read_json


AXIS = np.array([0.0, 0.8, -0.6])
BIAS = np.array([.02, -.03, .01])
ORIGIN = 70_000_000_000


def synthetic(offset_ns=0, *, latency_ns=0, terms=((.08, 2.9), (.05, 4.7)), axis=AXIS):
    frames = tuple(ORIGIN+frame_pts_ns(i, roll.FPS) for i in range(roll.FPS*roll.SECONDS))
    native = tuple(range(ORIGIN-500_000_000, ORIGIN+21_000_000_000, 5_000_000))
    imu_time = (np.asarray(native)+offset_ns-ORIGIN)*1e-9
    camera_time = (np.asarray(frames)-ORIGIN)*1e-9
    angle = np.zeros_like(camera_time)
    rate = np.zeros_like(imu_time)
    for amplitude, hz in terms:
        angular_frequency = 2*np.pi*hz
        angle += amplitude*np.sin(angular_frequency*camera_time)
        rate += amplitude*angular_frequency*np.cos(angular_frequency*imu_time)
    observed = tuple(t+latency_ns for t in native)
    rates = rate[:, None]*axis + BIAS
    take = roll.Take(Path("synthetic"), {}, frames, observed, rates, ((0, len(native)),), BIAS)
    return take, -np.diff(angle, prepend=np.nan)


class NativeTimingTest(TestCase):
    def test_signed_offsets_and_report(self):
        for offset in (-23_000_000, 37_000_000):
            with self.subTest(offset=offset):
                take, angles = synthetic(offset)
                report, curve = timing.estimate(take, angles, AXIS)
                self.assertEqual(report["acceptance"], "PASS", report)
                self.assertEqual(report["offset_ns"], offset)
                self.assertEqual(len(curve), 401)
                self.assertEqual(report["valid_pairs"], 599)
                self.assertEqual(report["frame_support_fraction"], 1)
                self.assertGreater(report["phase3a_reference_score"], 0)

    def test_later_native_observation_requires_more_negative_offset(self):
        take, angles = synthetic(-1_000_000, latency_ns=7_000_000)
        report, _ = timing.estimate(take, angles, AXIS)
        self.assertEqual(report["acceptance"], "PASS", report)
        self.assertEqual(report["offset_ns"], -8_000_000)

    def test_axis_cross_check_and_signed_reference(self):
        take, angles = synthetic()
        reversed_axis, _ = timing.estimate(take, angles, -AXIS)
        self.assertLess(reversed_axis["signed_peak_correlation"], -.99)
        self.assertEqual(reversed_axis["acceptance"], "FAIL")
        tilted = np.cos(np.pi/9)*AXIS+np.sin(np.pi/9)*np.array([1., 0., 0.])
        take, angles = synthetic(axis=tilted)
        report, _ = timing.estimate(take, angles, AXIS)
        self.assertAlmostEqual(report["axis_discrepancy_deg_modulo_sign"], 20)
        self.assertEqual(report["acceptance"], "FAIL")

    def test_gap_is_split_and_never_interpolated(self):
        take, angles = synthetic()
        i = len(take.imu_times)//2
        stamps = take.imu_times[:i]+take.imu_times[i+1:]
        spans = roll.imu_sections(stamps, ["queued"]*len(stamps))
        self.assertEqual(stamps[i]-stamps[i-1], 10_000_000)
        self.assertEqual(spans, ((0, i), (i, len(stamps))))
        with self.assertRaisesRegex(ValueError, "continuous supported"):
            timing.estimate(replace(take, imu_times=stamps, rates=np.delete(take.rates, i, axis=0), sections=spans),
                            angles, AXIS)

    def test_missing_imu_id_rejected_even_with_good_timestamp_spacing(self):
        take, _ = synthetic()
        frames = [dict(zip(roll.CAM_HEADER, (str(i), str(i+13), str(t), "1000", str(t+200),
                                            str(frame_pts_ns(i, roll.FPS)), "queued", "crop")))
                  for i, t in enumerate(take.frame_times)]
        samples = [{"sample_id": str(i), "status": "queued"} for i in (0, 1, 3)]
        meta = {"status": timing.CAPTURE_LABEL, "purpose": "calibration", "size": list(roll.SIZE), "fps": roll.FPS,
                "frames": len(frames), "imu_logged": len(samples), "imu_queue_dropped": 0}
        with patch.object(roll, "rows", side_effect=(frames, samples)):
            with self.assertRaisesRegex(ValueError, "IMU CSV"):
                roll.read_take(take.path, "calibration", metadata=meta, capture_label=timing.CAPTURE_LABEL)

    def test_low_motion_ambiguous_and_boundary_peaks(self):
        for signal, offset, criterion in (((), 0, "excitation"), (((.08, 5.),), 0, "ambiguous"),
                                          (((.08, 2.9), (.05, 4.7)), 200_000_000, "boundary")):
            with self.subTest(criterion=criterion):
                take, angles = synthetic(offset, terms=signal)
                report, _ = timing.estimate(take, angles, AXIS)
                self.assertEqual(report["acceptance"], "FAIL")
                self.assertIn(criterion, " ".join(report["failed_gates"]))

    def test_independent_take_must_validate_frozen_offset(self):
        take, angles = synthetic(26_000_000)
        accepted, _ = timing.estimate(take, angles, AXIS, 25_000_000)
        rejected, _ = timing.estimate(take, angles, AXIS, 38_000_000)
        self.assertEqual(accepted["acceptance"], "PASS", accepted)
        self.assertEqual(rejected["acceptance"], "FAIL")
        self.assertEqual(rejected["frozen_offset_ns"], 38_000_000)

    def test_candidate_deterministic_and_fails_if_estimates_disagree(self):
        first = {"offset_ns": -2_000_000, "capture_session": "A", "capture_manifest_sha256": "captureA",
                 "signed_peak_correlation": .99, "sensitivity_range_ns": [-5_000_000, 3_000_000],
                 "capture_identity": {"capture_revision": "synthetic"}}
        b = first | {"offset_ns": 1_000_000, "capture_session": "B", "capture_manifest_sha256": "captureB"}
        context = timing.Context({"axis_in_imu": AXIS.tolist()}, {}, Path("synthetic"))
        a_fit = first, "first", {}, {-1_000_000: .988}
        b_fit = {"inputs": {"predecessor_manifest_sha256": "first"}}
        with patch.object(timing, "checked_analysis", side_effect=[a_fit, (b, "second", b_fit, {-1_000_000: .99})]):
            self.assertEqual(timing.build_candidate(context)["offset_ns"], -1_000_000)
        mismatched = b | {"offset_ns": 4_000_000}
        with patch.object(timing, "checked_analysis", side_effect=[a_fit, (mismatched, "second", b_fit, {})]):
            with self.assertRaisesRegex(ValueError, "repeatability"):
                timing.build_candidate(context)

    def test_seal_tamper_and_camera_signature_mismatch(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            context = timing.Context({"camera_signature": {"rotation": 0}}, {}, Path(tmp))
            target = context.suite / "estimate-a"
            self.assertEqual(day3.run_experiment(target, "native-time-estimate-a", lambda _: {},
                                                 inputs={"qualification_context": {}}), "PASS")
            take, _ = synthetic()
            with patch.object(roll, "read_take", return_value=take), \
                    patch.object(roll, "camera_signature", return_value={"rotation": 180}):
                with self.assertRaisesRegex(ValueError, "camera signature"):
                    timing.load_capture(context, "estimate-a")
            (target / "outcome.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                context.sealed("estimate-a", "native-time-estimate-a")

    def test_failed_heldout_artifact_is_sealed_and_keeps_candidate(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            root = Path(tmp)
            context = timing.Context({"axis_in_imu": AXIS.tolist()}, {}, root)
            ex = {"git": {"revision": "synthetic", "working_tree_dirty": False},
                  "inputs": {"raw_encoder": "synthetic", "operator_ready": True,
                             "predecessor_manifest_sha256": "frozen_seal"}}
            candidate = {"offset_ns": 1_000_000, "capture_sessions": ["A", "B"],
                         "capture_identity": timing.capture_identity(ex)}
            take, angles = synthetic(13_000_000)
            take = replace(take, metadata={"session": "holdout"})
            with patch.object(timing, "require_frozen", return_value=(candidate, "frozen_seal")), \
                    patch.object(timing, "load_capture", return_value=(take, "holdout_seal", ex)), \
                    patch.object(timing, "decode_video"), \
                    patch.object(roll, "motion_stream", return_value=zip(angles, angles)):
                target = root / "qualification"
                self.assertEqual(day3.run_experiment(target, "native-time-qualify",
                                                     lambda out: timing.qualify(context, out)), "FAIL")
            artifact = read_json(target / "qualification.json")
            self.assertEqual(artifact["candidate"], candidate)
            self.assertEqual(artifact["independent_validation"]["offset_ns"], 13_000_000)
            self.assertEqual(len((target / "offset-curve.csv").read_text().splitlines()), 402)
            with self.assertRaisesRegex(day3.Blocked, "must pass"):
                day3.checked_evidence(target, "native-time-qualify")

    def test_native_motion_guard_runs_before_any_hardware_access(self):
        args = ["live_roll", "roll", "work", "output", "--library", "warp.so", "--imu-backend", "native",
                "--imu-library", "imu.so", "--calibration", "cal", "--fit", "fit", "--evaluation", "eval",
                "--reference", "reference"]
        with patch("sys.argv", args), patch.object(day3, "require_pi") as device, redirect_stderr(StringIO()) as log:
            with self.assertRaises(SystemExit) as exit_status:
                live_roll.main()
            self.assertEqual(exit_status.exception.code, 2)
            self.assertIn("Native timing/offset validity awaits review", log.getvalue())
            device.assert_not_called()
