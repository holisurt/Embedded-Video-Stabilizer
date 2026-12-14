"""Exercise the real offline boundary with a small generated, labeled dataset."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from embedded_video_stabilizer.config import load_config
from embedded_video_stabilizer.evaluation import evaluate_synthetic
from embedded_video_stabilizer.offline import stabilize
from embedded_video_stabilizer.recording import load_replay, read_json, rows, write_json, write_rows
from embedded_video_stabilizer.synthetic import generate_dataset

ROOT = Path(__file__).resolve().parents[2]


class OfflineTest(unittest.TestCase):
    def test_measured_contract_rejects_injected_gaps_even_with_permissive_metadata(self):
        config = load_config(ROOT / "configs/default.toml")
        config["camera"].update(width=160, height=96)
        with TemporaryDirectory() as temp:
            dataset = Path(temp) / "fault-fixture"
            generate_dataset(dataset, config, scenario="stationary", seed=16, seconds=1)
            meta_path = dataset / "metadata.json"
            meta = read_json(meta_path)
            meta.update(status="measured", max_imu_gap_ns=500_000_000)
            for clock in (meta["imu_clock"], meta["camera_clock"]):
                clock.update(scale="boottime", quality="host_poll")
            write_json(meta_path, meta)
            cal_path = dataset / "calibration.json"
            cal = read_json(cal_path)
            cal.update(status="measured")
            cal["provenance"]["source"] = "fault injection exercising measured input validation"
            write_json(cal_path, cal)
            path = dataset / "imu.csv"
            raw = list(rows(path))
            for row in raw:
                row["timestamp_quality"] = "host_poll"
            write_rows(path, raw[0], [r.values() for r in raw])
            self.assertEqual(load_replay(dataset, config).gyro.max_gap_ns, 9_999_999)
            for gap_ms in (10, 20, 50, 100, 440):
                with self.subTest(gap_ms=gap_ms):
                    injected = [row.copy() for row in raw]
                    for row in injected[10:]:
                        row["timestamp_ns"] = str(int(row["timestamp_ns"]) + (gap_ms-5)*1_000_000)
                    write_rows(path, raw[0], [r.values() for r in injected])
                    with self.assertRaisesRegex(ValueError, "gap"):
                        stabilize(dataset, Path(temp) / f"output-{gap_ms}", config)
                    self.assertFalse((Path(temp) / f"output-{gap_ms}").exists())

    def test_software_video_lineage_decode_and_timestamp_rejection(self):
        config = load_config(ROOT / "configs/default.toml", ROOT / "configs/offline.toml")
        config["camera"].update(width=160, height=96)
        config["stabilization"]["lookahead_frames"] = 4
        with TemporaryDirectory(dir=ROOT / "outputs") as temp:
            dataset = Path(temp) / "fixture"
            result = Path(temp) / "stabilized"
            generate_dataset(dataset, config, scenario="shake", seed=16, seconds=1)
            report = stabilize(dataset, result, config)
            metrics = evaluate_synthetic(dataset, result, check=False)
            self.assertEqual(report["peak_pending_frames"], 5)
            self.assertEqual(metrics["decoded_frames"], {"raw": 30, "stabilized": 30})
            self.assertEqual(metrics["dropped_frames"], 0)
            self.assertLess(metrics["orientation_error_deg"]["max"], 0.03)
            self.assertGreater(metrics["jitter_reduction_percent"], 35)
            self.assertTrue((result / "comparison.png").is_file())
            self.assertTrue((result / "valid_mask.png").is_file())
            timestamps = dataset / "frames.csv"
            frame_rows = timestamps.read_text(encoding="utf-8").splitlines()
            timestamps.write_text("\n".join(frame_rows[:-1]) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "metadata count"):
                load_replay(dataset, config)
            metadata = read_json(dataset / "metadata.json")
            metadata["frame_count"] -= 1
            write_json(dataset / "metadata.json", metadata)
            incomplete = Path(temp) / "incomplete"
            with self.assertRaisesRegex(ValueError, "Decoded raw frame count"):
                stabilize(dataset, incomplete, config)
            self.assertFalse(incomplete.exists())
