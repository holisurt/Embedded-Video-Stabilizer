"""Injected Day 2+ failures. These tests do not open physical devices."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from embedded_video_stabilizer.encode import HardwareEncoder
from embedded_video_stabilizer.hybrid_runtime import FrameConsumer
from embedded_video_stabilizer.replay_prefetch import ReplayDecoder


class RuntimeHardeningTest(TestCase):
    def test_encoder_reaps_child_if_selector_initialization_fails(self):
        with TemporaryDirectory() as directory:
            enc = HardwareEncoder(Path(directory) / "output.mp4", (16, 16), fps=30, bitrate=1000)
            real_popen = subprocess.Popen
            children = []

            def fake_popen(_args, **kwargs):
                child = real_popen([sys.executable, "-c", "import time; time.sleep(30)"], **kwargs)
                children.append(child)
                return child

            try:
                with patch("embedded_video_stabilizer.encode.subprocess.Popen", fake_popen), patch(
                    "embedded_video_stabilizer.encode.DefaultSelector", side_effect=OSError("injected selector error")
                ):
                    with self.assertRaisesRegex(OSError, "selector"):
                        enc.__enter__()
                self.assertIsNotNone(children[0].poll(), "partially initialized encoder left a live child")
                self.assertTrue(children[0].stdin.closed)
                self.assertTrue(children[0].stdout.closed)
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()
                        child.wait()
                    child.stdin.close()
                    child.stdout.close()

    def test_encoder_reports_zero_progress_write(self):
        enc = HardwareEncoder(Path("unused.mp4"), (16, 16), fps=30, bitrate=1000)
        enc._fd = -1
        with patch("embedded_video_stabilizer.encode.os.write", return_value=0), patch(
            "embedded_video_stabilizer.encode.monotonic", side_effect=[0, 6]
        ):
            with self.assertRaisesRegex(RuntimeError, "no progress"):
                enc.submit(np.zeros((16, 16, 4), dtype=np.uint8))

    def test_frame_ledger_rejects_duplicate_ids_and_reversed_timestamps(self):
        config = {"camera": {"width": 16, "height": 16, "target_fps": 30}}
        with TemporaryDirectory() as directory:
            with FrameConsumer(Path(directory), config, library=None, backend="bypass",
                               hardware_encode=False) as consumer:
                frame = np.zeros((16, 16, 4), dtype=np.uint8)
                consumer.emit(frame, frame_id=5, sensor_ns=10)
                with self.assertRaisesRegex(ValueError, "increase"):
                    consumer.emit(frame, frame_id=5, sensor_ns=11)
                with self.assertRaisesRegex(ValueError, "increase"):
                    consumer.emit(frame, frame_id=6, sensor_ns=9)
                self.assertEqual(consumer.processed, 1)

    def test_output_storage_error_propagates_and_consumer_can_reopen(self):
        config = {"camera": {"width": 16, "height": 16, "target_fps": 30}}
        with TemporaryDirectory() as directory:
            target = Path(directory)
            (target / "pipeline_frames.csv").mkdir()
            consumer = FrameConsumer(target, config, library=None, backend="bypass", hardware_encode=False)
            with self.assertRaises(OSError):
                with consumer:
                    self.fail("storage setup should fail before the run")
            os.rmdir(target / "pipeline_frames.csv")
            with consumer:
                self.assertEqual(consumer.processed, 0)

    def test_replay_worker_stops_with_a_full_queue(self):
        def frames(*_args):
            while True:
                yield np.zeros((16, 16, 3), dtype=np.uint8)

        with patch("embedded_video_stabilizer.replay_prefetch.decode_video", frames):
            with ReplayDecoder(Path("unused.mp4"), (16, 16), fps=30, capacity=1) as decoder:
                decoder.frames.get(timeout=2)
        self.assertFalse(decoder._thread.is_alive())
        self.assertLessEqual(decoder.peak, 1)


    def test_encoder_backpressure_has_bounded_timeout(self):
        enc = HardwareEncoder(Path("unused.mp4"), (16, 16), fps=30, bitrate=1000)
        enc._fd = -1
        from unittest.mock import Mock
        enc._selector = Mock()
        enc._selector.select.return_value = []
        with patch("embedded_video_stabilizer.encode.os.write", side_effect=BlockingIOError):
            with self.assertRaisesRegex(TimeoutError, "backpressure"):
                enc.submit(np.zeros((16, 16, 4), dtype=np.uint8))
        enc._selector.select.assert_called_once()
        self.assertEqual(enc.submitted, 0)

    def test_encoder_closed_subprocess_pipe_is_reported(self):
        enc = HardwareEncoder(Path("unused.mp4"), (16, 16), fps=30, bitrate=1000)
        enc._fd = -1
        with patch("embedded_video_stabilizer.encode.os.write", side_effect=BrokenPipeError):
            with self.assertRaisesRegex(RuntimeError, "closed its input"):
                enc.submit(np.zeros((16, 16, 4), dtype=np.uint8))
        self.assertEqual(enc.submitted, 0)

    def test_imu_register_read_failure_stops_and_closes_bus(self):
        from contextlib import AbstractContextManager
        from types import SimpleNamespace
        from embedded_video_stabilizer.imu.mpu6050 import Mpu6050Source
        closed = []

        class FailedBus(AbstractContextManager):
            def __init__(self, _number):
                pass

            def read_byte_data(self, *_args):
                raise OSError("injected I2C failure")

            def __exit__(self, *_exc):
                closed.append(True)

        with patch.dict(sys.modules, {"smbus2": SimpleNamespace(SMBus=FailedBus)}):
            with self.assertRaisesRegex(RuntimeError, "startup failed") as result:
                with Mpu6050Source(observe=lambda *_args: None):
                    self.fail("I2C failure was not propagated")
        self.assertIsInstance(result.exception.__cause__, OSError)
        self.assertEqual(closed, [True])

    def test_sustained_watchdog_baseline_and_safety_limits(self):
        from scripts.reliability_pi_day2x import GIB, safety_reason

        self.assertIsNone(safety_reason(50, 0x10000, 0x10000, 3*GIB, 240_000, 240_000))
        self.assertIn("thermal", safety_reason(50, 0x10000, 0, 3*GIB, 240_000, None))
        self.assertIn("75", safety_reason(75, 0, 0, 3*GIB, 240_000, None))
        self.assertIn("GiB", safety_reason(50, 0, 0, GIB-1, 240_000, None))
        self.assertIn("RSS", safety_reason(50, 0, 0, 3*GIB, 600_000, 240_000))

    def test_watchdog_preserves_cpu_and_vm_counters_without_psi(self):
        from io import StringIO
        from scripts.reliability_pi_day2x import host_activity

        def text(path):
            if path.name == "io":
                raise FileNotFoundError("fixture has no PSI")
            return "nr_dirty 7\nnr_writeback 2\npgmajfault 11\n"

        with patch.object(Path, "open", return_value=StringIO("cpu 1 2 3 4 5 6 7 8\n")), patch.object(
            Path, "read_text", text
        ):
            self.assertEqual(host_activity(), (36, 4, 5, None, 7, 2, 11))

    def test_color_conversion_preserves_chromatic_order_and_planes(self):
        from embedded_video_stabilizer.encode.i420 import I420Converter

        red = np.empty((16, 16, 4), dtype=np.uint8)
        red[:] = [0, 0, 255, 0]
        for backend in ("opencv", "libyuv"):
            with self.subTest(backend=backend):
                try:
                    converter = I420Converter((16, 16), backend)
                except OSError as error:
                    if backend == "libyuv" and not os.getenv("EVS_REQUIRE_LIBYUV"):
                        continue
                    raise error
                flat = converter.convert(red).ravel()
                np.testing.assert_allclose(flat[:256], 82, atol=1)
                np.testing.assert_allclose(flat[256:320], 90, atol=1)
                np.testing.assert_allclose(flat[320:], 240, atol=1)
                self.assertIs(converter.convert(red), converter.output)

    def test_imu_summary_preserves_window_and_discards_large_raw_columns(self):
        import tracemalloc
        from embedded_video_stabilizer.live import summarize_imu_csv

        def observations(_path):
            for index in range(10_002):
                start = index*5_000_000
                yield {"ready_ns": str(start), "read_start_ns": str(start+1000),
                       "read_complete_ns": str(start+2_001_000), "status": "queued" if index != 5 else "drop_newest",
                       "raw_unused_columns": f"{index:02048d}"}

        with patch("embedded_video_stabilizer.live.rows", observations):
            tracemalloc.start()
            try:
                summary = summarize_imu_csv(Path("unused.csv"), 5_000_000, 50_000_000_000)
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
        self.assertEqual(summary["count"], 10_000)
        self.assertEqual(summary["active_queue_drops"], 1)
        self.assertEqual(summary["fps_or_hz"], 200)
        self.assertEqual(summary["read_time"]["median_ms"], 2)
        self.assertLess(peak, 5*1024*1024)

    def test_imu_reports_discontinuous_ids_and_exact_gap_separately(self):
        from embedded_video_stabilizer.live import summarize_imu_csv

        def observation(sample_id, ready_ns, status="queued"):
            return {"sample_id": str(sample_id), "ready_ns": str(ready_ns), "read_start_ns": str(ready_ns),
                    "read_complete_ns": str(ready_ns+1_000_000), "status": status}

        rows = [observation(100, 5_000_000), observation(102, 15_000_000),
                observation(103, 20_000_000, "drop_newest")]
        with patch("embedded_video_stabilizer.live.rows", return_value=rows):
            info = summarize_imu_csv(Path("unused.csv"), 0, 30_000_000)
        self.assertEqual(info["intervals_at_or_over_10ms"], 1)
        self.assertEqual(info["gaps_over_limit"], 0)
        self.assertEqual(info["active_queue_drops"], 1)
        self.assertEqual(info["missing_logged_sample_ids"], 1)
        self.assertFalse(info["continuous_observation"])

    def test_batched_csv_preserves_order_final_partial_batch_and_errors(self):
        from embedded_video_stabilizer.imu.live_capture import BATCH_ROWS, observation_writer
        from unittest.mock import Mock

        expected = [(i,) for i in range(BATCH_ROWS*2+3)]
        seen = []
        writer = Mock()
        writer.writerows.side_effect = seen.extend
        with observation_writer(writer, True) as enqueue:
            for row in expected:
                enqueue(row)
        self.assertEqual(seen, expected)
        self.assertEqual(writer.writerows.call_count, 3)
        writer.writerows.side_effect = OSError("injected storage failure")
        with self.assertRaisesRegex(RuntimeError, "CSV writer failed"):
            with observation_writer(writer, True) as enqueue:
                enqueue((0,))

    def test_imu_writer_trace_preserves_batch_id_range_and_clock_order(self):
        from embedded_video_stabilizer.imu.live_capture import observation_writer
        from unittest.mock import Mock

        data, trace = Mock(), Mock()
        with patch("embedded_video_stabilizer.imu.live_capture.BATCH_ROWS", 2), \
                observation_writer(data, True, batch_trace=trace) as enqueue:
            for sample_id in (5, 6, 7):
                enqueue((sample_id,))
        trace_rows = [call.args[0] for call in trace.writerow.call_args_list]
        self.assertEqual([row[:2] for row in trace_rows], [(5, 6), (7, 7)])
        self.assertTrue(all(before <= start <= end for _, _, before, start, end in trace_rows))

    def test_batched_csv_isolates_stalled_writer_and_fails_on_full_backlog(self):
        from threading import Event
        from unittest.mock import Mock
        from embedded_video_stabilizer.imu.live_capture import observation_writer

        entered, release = Event(), Event()
        writer = Mock()
        seen = []

        def blocked(rows):
            entered.set()
            if not release.wait(2):
                raise TimeoutError("test did not release writer")
            seen.extend(rows)

        writer.writerows.side_effect = blocked
        with patch("embedded_video_stabilizer.imu.live_capture.BATCH_ROWS", 2), patch(
            "embedded_video_stabilizer.imu.live_capture.BATCH_CAPACITY", 1
        ), observation_writer(writer, True) as enqueue:
            try:
                enqueue((0,))
                enqueue((1,))
                self.assertTrue(entered.wait(1))
                enqueue((2,))
                enqueue((3,))
                enqueue((4,))
                with self.assertRaisesRegex(RuntimeError, "fixed capacity"):
                    enqueue((5,))
                self.assertEqual(seen, [])
            finally:
                release.set()
        self.assertEqual(seen, [(i,) for i in range(6)])
