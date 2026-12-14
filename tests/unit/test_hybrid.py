"""Host-only Day 2 checks for profiles, guards and acquisition contracts."""

from contextlib import AbstractContextManager
from pathlib import Path
from struct import pack
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from embedded_video_stabilizer.capture import CameraSource
from embedded_video_stabilizer.config import load_config
from embedded_video_stabilizer.hybrid import BlockedMode, Mode, guard_mode
from embedded_video_stabilizer.imu.mpu6050 import ImuObservation, Mpu6050Source, REGISTERS, stationary_bias
from embedded_video_stabilizer.recording import write_json

ROOT = Path(__file__).resolve().parents[2]


class Day2ContractTest(unittest.TestCase):
    def test_profiles_preserve_720p_settings_and_scale_bitrate(self):
        for name, size, bps in (
            ("360p", (640, 360), 1_000_000), ("540p", (960, 540), 2_000_000),
            ("720p", (1280, 720), 4_000_000),
        ):
            with self.subTest(name=name):
                config = load_config(ROOT / "configs/default.toml", ROOT / f"configs/{name}.toml",
                                     ROOT / "configs/imu-mpu6050.toml")
                self.assertEqual((config["camera"]["width"], config["camera"]["height"]), size)
                self.assertEqual(config["camera"]["target_fps"], 30)
                self.assertEqual(config["encode"]["bitrate_bps"], bps)
                self.assertEqual(config["imu"]["target_hz"], 200)
                self.assertEqual(config["stabilization"]["lookahead_frames"], 15)
                self.assertEqual(config["stabilization"]["strength"], 0.5)
                self.assertEqual(config["stabilization"]["crop_zoom"], 1.15)
                self.assertEqual(config["runtime"]["frame_queue_capacity"], 24)

    def test_pre_rig_guard(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "synthetic.json"
            write_json(path, {"schema_version": 1, "status": "synthetic"})
            with self.assertRaisesRegex(BlockedMode, "rigid assembly"):
                guard_mode(Mode.LIVE_CALIBRATED_STABILIZATION, size=(640, 360), calibration=None)
            with self.assertRaisesRegex(BlockedMode, "measured calibration"):
                guard_mode(Mode.LIVE_CALIBRATED_STABILIZATION, size=(640, 360), calibration=path)
            with self.assertRaisesRegex(ValueError, "no motion calibration"):
                guard_mode(Mode.LIVE_DIAGNOSTIC_WARP, size=(640, 360), calibration=path)
            guard_mode(Mode.LIVE_DIAGNOSTIC_WARP, size=(640, 360), calibration=None)

    def test_camera_stride_copy_sequence_and_overload(self):
        plane = np.full((4, 20), 7, dtype=np.uint8)
        view = plane[:, :16].reshape(4, 4, 4)

        class FakeMappedArray(AbstractContextManager):
            def __init__(self, _request, _name, *, write):
                if write:
                    raise AssertionError("Camera ownership is read-only")
                self.array = view

            def __exit__(self, *_exc):
                return None

        observed = []
        camera = CameraSource((4, 4), fps=30, capacity=1, rotate_180=True,
                              observe=lambda frame, status: observed.append((frame.frame_id, status)),
                              limit_frames=3)
        camera._mapped_array = FakeMappedArray
        camera.configuration = {"main": {"stride": 20}}
        for index in range(3):
            request = SimpleNamespace(
                get_metadata=lambda: {"SensorTimestamp": 1_000_000 + index * 33_333_333,
                                      "ExposureTime": 10, "ScalerCrop": (0, 0, 16, 9)},
                request=SimpleNamespace(buffers={"main": SimpleNamespace(metadata=SimpleNamespace(sequence=index+5))}),
                stream_map={"main": "main"},
            )
            camera._on_request(request)
        plane[:] = 0
        frames = list(camera.frames())
        self.assertEqual(camera.dropped, 2)
        self.assertEqual(camera.peak, 1)
        self.assertEqual(observed, [(0, "queued"), (1, "drop_newest"), (2, "drop_newest")])
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].camera_sequence, 5)
        self.assertTrue(np.all(frames[0].pixels == 7))

    def test_imu_registers_raw_conversion_and_stationarity(self):
        writes = {}
        completed = []

        class FakeBus(AbstractContextManager):
            def __init__(self, bus):
                if bus != 1:
                    raise AssertionError("wrong bus")

            def write_byte_data(self, address, reg, value):
                if address != 0x68:
                    raise AssertionError("wrong address")
                writes[reg] = value

            def read_byte_data(self, _address, reg):
                return {0x75: 0x68, 0x3A: 1}.get(reg, writes.get(reg))

            def read_i2c_block_data(self, _address, reg, length):
                if (reg, length) != (0x3B, 14):
                    raise AssertionError("wrong burst")
                return list(pack(">7h", 0, 0, -16384, 9, -100, 0, 100))

            def __exit__(self, *_exc):
                completed.append(True)

        with patch.dict(sys.modules, {"smbus2": SimpleNamespace(SMBus=FakeBus)}):
            with Mpu6050Source(capacity=8, observe=lambda _record, _status: None) as source:
                sample = source.get()
        self.assertEqual(writes, REGISTERS)
        self.assertEqual(completed, [True])
        self.assertEqual(sample.raw_counts, (0, 0, -16384, 9, -100, 0, 100))
        np.testing.assert_allclose(sample.omega_rad_s, np.deg2rad(np.array([-100, 0, 100])/65.5))
        self.assertLessEqual(sample.ready_observed_ns, sample.read_start_ns)
        self.assertLessEqual(sample.read_start_ns, sample.read_complete_ns)
        stable = [ImuObservation(i, 5*i, 5*i+1, 5*i+2, sample.raw_counts) for i in range(200)]
        estimate = stationary_bias(stable, provenance="analytical host fixture")
        np.testing.assert_allclose(estimate.omega_rad_s, sample.omega_rad_s)
        stable[0] = ImuObservation(0, 0, 1, 2, (0, 0, 0, 0, 0, 0, 30000))
        with self.assertRaisesRegex(ValueError, "noise threshold"):
            stationary_bias(stable, provenance="moving fixture")
