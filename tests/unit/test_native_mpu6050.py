"""Synthetic FFI relay contract. The fake library opens no I2C device."""

from pathlib import Path
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from embedded_video_stabilizer.imu.native_mpu6050 import NativeMpu6050Source


class NativeRelayTest(TestCase):
    def test_relay_retains_observations_and_reports_native_overflow(self):
        library = Mock()
        library.evs_imu_open.return_value = 1
        library.evs_imu_peak.return_value = 2
        seen = []
        reported = Event()

        def read(_handle, pointer, _timeout, error, _size):
            if len(seen) == 2:
                error.value = b"Native MPU6050 FIFO overflow at observation 2"
                return -2
            sample = pointer._obj
            sample.id = len(seen)
            sample.ready_ns = 1_000_000_000 + sample.id*12_000_000
            sample.read_start_ns = sample.ready_ns + 100
            sample.read_complete_ns = sample.ready_ns + 200
            sample.raw[:] = (0, 0, 16384, 0, -100, 20, 10)
            return 1

        library.evs_imu_read.side_effect = read
        library.evs_imu_stop.side_effect = lambda _handle: reported.set()
        with patch("embedded_video_stabilizer.imu.native_mpu6050.c.CDLL", return_value=library):
            with NativeMpu6050Source(Path("fixture.so"), capacity=4, observe=lambda sample, _: seen.append(sample)) as source:
                self.assertTrue(reported.wait(1))
                with self.assertRaisesRegex(RuntimeError, "IMU capture failed"):
                    source.get()
        self.assertEqual(seen[1].ready_observed_ns-seen[0].ready_observed_ns, 12_000_000)
        self.assertEqual(seen[0].raw_counts[4:], (-100, 20, 10))
        self.assertEqual((source.captured, source.dropped, source.native_overflow, source.native_peak), (2, 0, 1, 2))
        library.evs_imu_close.assert_called_once_with(1)
