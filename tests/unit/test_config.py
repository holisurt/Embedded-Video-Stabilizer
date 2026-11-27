"""Tests for Day 0 profile rules and the hardware calibration guard."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from embedded_video_stabilizer.calibration import load_measured_calibration
from embedded_video_stabilizer.config import load_config, validate_config

CONFIGS = Path(__file__).resolve().parents[2] / "configs"
DEFAULTS = CONFIGS / "default.toml"
OUTPUTS = CONFIGS.parent / "outputs"


class ConfigurationTest(unittest.TestCase):
    def test_host_profiles(self):
        self.assertEqual(load_config(DEFAULTS)["runtime"]["mode"], "offline")
        synthetic = load_config(DEFAULTS, CONFIGS / "offline.toml")
        self.assertEqual(synthetic["runtime"]["mode"], "synthetic")

    def test_hardware_candidates(self):
        for driver, bus, rate in (("mpu6050", "i2c", 200), ("icm42688p", "spi", 500)):
            with self.subTest(driver=driver):
                profile = load_config(
                    DEFAULTS, CONFIGS / "pi4.toml", CONFIGS / f"imu-{driver}.toml"
                )
                self.assertEqual(profile["runtime"]["mode"], "hardware")
                self.assertEqual(profile["warp"]["backend"], "egl_gles")
                self.assertEqual(profile["encode"]["backend"], "v4l2_m2m")
                self.assertTrue(profile["calibration"]["require_measured"])
                self.assertEqual(profile["imu"]["bus"], bus)
                self.assertEqual(profile["imu"]["target_hz"], rate)

    def test_queue_needs_current_frame_and_lookahead(self):
        profile = load_config(DEFAULTS)
        profile["runtime"]["frame_queue_capacity"] = 15
        with self.assertRaisesRegex(ValueError, "Queue"):
            validate_config(profile)

    def test_hardware_disallows_host_encoding(self):
        profile = load_config(DEFAULTS, CONFIGS / "pi4.toml")
        profile["encode"]["backend"] = "host_software"
        with self.assertRaisesRegex(ValueError, "hardware H.264"):
            validate_config(profile)

    def test_overlays_reject_unknown_keys_and_wrong_types(self):
        with TemporaryDirectory(dir=OUTPUTS) as directory:
            overlay = Path(directory) / "invalid.toml"
            for setting, error in (("wicth = 1280", "Unknown"), ('width = "1280"', "type")):
                with self.subTest(setting=setting):
                    overlay.write_text(f"[camera]\n{setting}\n", encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, error):
                        load_config(DEFAULTS, overlay)

    def test_production_rejects_unmeasured_or_missing_calibration(self):
        with self.assertRaisesRegex(ValueError, "measured calibration"):
            load_measured_calibration(
                CONFIGS / "calibration.example.json", width=1280, height=720
            )
        with TemporaryDirectory(dir=OUTPUTS) as directory:
            with self.assertRaises(FileNotFoundError):
                load_measured_calibration(Path(directory) / "missing.json", width=1280, height=720)
