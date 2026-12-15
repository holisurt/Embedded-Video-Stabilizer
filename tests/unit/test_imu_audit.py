"""Synthetic timing evidence for scope and accounting regressions."""

from unittest import TestCase

from embedded_video_stabilizer.imu_audit import gap_rows, interval_phase, post_read_remainder
from embedded_video_stabilizer.imu.mpu6050 import DETAILED_TIMING_FIELDS, TIMING_FIELDS, Mpu6050Source, REGISTERS


class ImuAuditTest(TestCase):
    def test_scopes_and_exact_10ms_gap_use_adjusted_open_interval(self):
        left = {"sample_id": "2", "ready_ns": "10000000", "read_start_ns": "10000100",
                "read_complete_ns": "12000000", "publication_ns": "1000", "schedstat_read_wall_ns": "500"}
        right = {"sample_id": "3", "ready_ns": "20000000", "poll_wall_ns": "1000000", "wait_wall_ns": "5000000",
                 "previous_csv_wall_ns": "20000", "scheduler_wait_ns": "100000"}
        camera = [{"frame_id": i, "sensor_ns": str(t)} for i, t in enumerate((9_000_000, 15_000_000, 19_000_000))]
        gpu = [{"frame_id": "10", "status": "stabilized", "gpu_start_ns": "10000000", "gpu_done_ns": "11000000"}]
        event, = gap_rows([left, right], camera, gpu, [10_000_000, 20_000_000], -1_000_000, {}, [])
        self.assertEqual(event["interval_ns"], 10_000_000)
        self.assertEqual(event["observation_phase"], "active")
        self.assertEqual(event["camera_frames_strictly_inside_mapped_gap"], "1")
        self.assertEqual(event["gpu_calls_overlapping_post_read_span"], "")
        self.assertEqual(event["unattributed_post_read_ns"], 1_978_500)
        self.assertEqual(event["schedstat_delta_publication_to_publication_ns"], 100_000)
        self.assertIsNone(post_read_remainder(left, {"ready_ns": "20000000"}))
        bounds = [10, 20]
        self.assertEqual(interval_phase(0, 9, bounds), "before_active")
        self.assertEqual(interval_phase(21, 22, bounds), "after_active")
        self.assertEqual(interval_phase(5, 15, bounds), "crosses_active_boundary")

    def test_poll_sleep_and_extended_schema_from_fake_mpu6050(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch

        class FakeBus:
            def __init__(self, _bus):
                self.polls = 0

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return None

            def write_byte_data(self, *_):
                return None

            def read_byte_data(self, _address, register):
                if register == 0x3A:
                    self.polls += 1
                    return self.polls % 2
                return 0x68 if register == 0x75 else REGISTERS[register]

            def read_i2c_block_data(self, *_):
                return [0]*14

        observations = []
        with patch.dict(sys.modules, {"smbus2": SimpleNamespace(SMBus=FakeBus)}):
            with Mpu6050Source(observe=lambda *_: None, detailed_timing=True,
                               timing=lambda _sample, _status, details: observations.append(details)) as source:
                source.get()
                source.get()
        self.assertTrue(observations)
        names = TIMING_FIELDS + DETAILED_TIMING_FIELDS
        self.assertTrue(all(len(data) == len(names) for data in observations))
        first = dict(zip(names, observations[0]))
        self.assertEqual(first["wait_count"], 1)
        self.assertEqual(first["wait_requested_ns"], 500_000)
        self.assertGreaterEqual(first["wait_wall_ns"], first["wait_requested_ns"])
        self.assertGreater(first["poll_wall_ns"], 0)
