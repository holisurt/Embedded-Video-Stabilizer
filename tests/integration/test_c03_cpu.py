"""C03 CPU video, clock and calibration boundaries on analytic synthetic inputs."""

from contextlib import redirect_stderr
from dataclasses import replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from embedded_video_stabilizer import c03, c03_fixture, day3
from embedded_video_stabilizer.recording import load_replay, read_json, rows, write_json, write_rows
from embedded_video_stabilizer.stab.orientation import to_rotation_matrix
from scripts import day3c_cpu

SIZE = (320, 180)


class C03CpuTest(TestCase):
    def test_video_and_imu_with_known_ground_truth(self):
        with TemporaryDirectory() as work:
            for scenario, offset in (("stationary", 7250), ("x", 7250), ("y", -12250), ("z", 7250),
                                     ("xyz", 7250), ("xyz", -12250)):
                with self.subTest(scenario=scenario, offset_us=offset):
                    target = Path(work) / f"{scenario}-{offset}"
                    result = day3c_cpu.demo(target, scenario=scenario, offset_us=offset, size=SIZE, seconds=2, seed=16)
                    self.assertEqual(result["status"], "PASS", result)
                    self.assertEqual(result["frames_scored"], 60)
                    self.assertEqual(result["landmarks_per_frame"], 9)
                    self.assertLess(result["pose_estimate_max_error_deg"], .06)
                    self.assertEqual(result["warp_and_crop"]["input_distortion_model"], "opencv")
                    self.assertTrue((target / "result" / "comparison.mp4").is_file())
                    self.assertEqual((target / "SHA256SUMS").read_text(), day3.evidence_manifest(target))
                    if scenario in ("x", "y", "z"):
                        measured = result["orientation_rms_deg"]["before"]
                        ix = "xyz".index(scenario)
                        self.assertGreater(measured[ix], 1.)
                        self.assertLess(max(v for i, v in enumerate(measured) if i != ix), 1e-5)

    def test_ground_truth_detects_wrong_rotation_axes_and_offset_sign(self):
        with TemporaryDirectory() as work:
            dataset = Path(work) / "fixture"
            c03_fixture.generate_fixture(dataset, scenario="xyz", offset_ns=-12_250_000,
                                         size=SIZE, fps=30, seconds=1, seed=16)
            config = {"camera": {"width": SIZE[0], "height": SIZE[1], "target_fps": 30},
                      "runtime": {"mode": "synthetic"}}
            replay = load_replay(dataset, config, allow_distorted=True)
            truth = read_json(dataset / "truth.json")
            exact = np.asarray(truth["world_to_camera"]) @ np.asarray(truth["initial_imu_time_camera_pose"]).T

            def maximum_error(candidate):
                measured = np.array([to_rotation_matrix(q) for q in c03.frame_orientations(candidate).quaternions])
                return max(np.degrees(np.linalg.norm(cv2.Rodrigues(a @ b.T)[0]))
                           for a, b in zip(measured, exact, strict=True))

            self.assertLess(maximum_error(replay), .06)
            self.assertGreater(maximum_error(replace(replay, calibration=replace(
                replay.calibration, R_ci=replay.calibration.R_ci.T))), 1.)
            wrong_offset = replace(replay.alignment, imu_to_camera_offset_ns=12_250_000)
            self.assertGreater(maximum_error(replace(replay, alignment=wrong_offset)), 1.)
            bias = np.asarray(replay.calibration.bias.omega_rad_s)
            reversed_rates = tuple(replace(s, omega_rad_s=tuple(2*bias - s.omega_rad_s)) for s in replay.gyro.samples)
            self.assertGreater(maximum_error(replace(replay, gyro=replace(replay.gyro, samples=reversed_rates))), 1.)

    def test_missing_imu_and_invalid_or_uncovered_timestamps_fail_before_output(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            dataset = root / "fixture"
            result = root / "result"
            c03_fixture.generate_fixture(dataset, scenario="xyz", offset_ns=7_250_000,
                                         size=SIZE, fps=30, seconds=1, seed=16)
            imu = dataset / "imu.csv"
            frames = dataset / "frames.csv"
            originals = {path: list(rows(path)) for path in (imu, frames)}
            meta = read_json(dataset / "metadata.json")
            meta["max_imu_gap_ns"] = 100_000_000  # The C03 physical continuity bound still applies.
            write_json(dataset / "metadata.json", meta)
            for path, fault, message in ((imu, "missing", "Sample IDs"), (imu, "renumbered", "IMU gap"),
                                         (imu, "duplicate", "strictly increasing"),
                                         (frames, "duplicate", "strictly increasing"),
                                         (frames, "garbled", "invalid literal")):
                with self.subTest(path=path.name, fault=fault):
                    records = [record.copy() for record in originals[path]]
                    if fault in ("missing", "renumbered"):
                        records.pop(20)
                        if fault == "renumbered":
                            for i, record in enumerate(records):
                                record["sample_id"] = str(i)
                    else:
                        column = "timestamp_ns" if path == imu else "sensor_timestamp_ns"
                        records[20][column] = records[19][column] if fault == "duplicate" else "invalid"
                    write_rows(path, records[0], (r.values() for r in records))
                    with self.assertRaisesRegex(ValueError, message):
                        day3c_cpu.replay_synthetic(dataset, result)
                    self.assertFalse(result.exists())
                    write_rows(path, records[0], (r.values() for r in originals[path]))
            cal_file = dataset / "calibration.json"
            cal = read_json(cal_file)
            cal["imu_to_camera_offset_ns"] = 1_000_000_000
            write_json(cal_file, cal)
            with self.assertRaisesRegex(ValueError, "extrapolation is disabled"):
                day3c_cpu.replay_synthetic(dataset, result)
            self.assertFalse(result.exists())
            meta["status"] = "measured"
            write_json(dataset / "metadata.json", meta)
            with self.assertRaisesRegex(ValueError, "requires a synthetic dataset"):
                day3c_cpu.replay_synthetic(dataset, result)

    def test_measured_cli_rejects_failed_and_diagnostic_c02_artifacts(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            for command, status in (("validate", "FAIL"), ("fit", "PASS"), ("estimate-a-diagnosis", "PASS"),
                                    ("unregistered-diagnosis", "PASS")):
                with self.subTest(command=command, status=status):
                    bundle = root / command
                    bundle.mkdir()
                    if command != "unregistered-diagnosis":
                        write_json(bundle / "experiment.json", {"command": command, "protocol": day3c_cpu.c02.PROTOCOL})
                    write_json(bundle / "outcome.json", {"acceptance": status})
                    write_json(bundle / "extrinsics.json", {"R_CI": np.eye(3).tolist(), "offset_ns": 25_000_000})
                    (bundle / "SHA256SUMS").write_text(day3.evidence_manifest(bundle), encoding="utf-8")
                    output = root / "rejected"
                    with (redirect_stderr(StringIO()) as stderr,
                          patch.object(day3c_cpu.c02, "accepted_intrinsics", return_value={}),
                          patch.object(day3c_cpu.c03, "stabilize") as stabilize,
                          patch("sys.argv", ["day3c_cpu", "measured", str(root / "camera"), str(output),
                                             "--c01", str(root / "c01"), "--c02", str(bundle)]),
                          self.assertRaises(SystemExit) as exit_state):
                        day3c_cpu.main()
                    self.assertEqual(exit_state.exception.code, 1)
                    self.assertIn("PASS", stderr.getvalue())
                    self.assertFalse(output.exists())
                    stabilize.assert_not_called()
