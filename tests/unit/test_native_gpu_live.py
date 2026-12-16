"""Host-only faults and lineage checks for the native GPU rollout."""

from contextlib import contextmanager, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from embedded_video_stabilizer import day3, live_roll, native_live, temporary_rig as roll
from embedded_video_stabilizer.capture import boottime_ns
from embedded_video_stabilizer.live_roll_media import PAIR_HEADER, PairedOutput
from embedded_video_stabilizer.recording import frame_pts_ns, write_rows
from embedded_video_stabilizer.roll_stream import RollFrame

SIZE = (16, 12)


def processed(i, raw_color=10, gpu_color=20):
    shape = (SIZE[1], SIZE[0], 4)
    frame = RollFrame(i, 10_000+i, 11_000+i, np.full(shape, raw_color, np.uint8))
    return live_roll.ProcessedRollFrame(frame, np.full(shape, gpu_color, np.uint8), boottime_ns())


def media(frames, **kwargs):
    return PairedOutput(SIZE, frames, 30, memory_available=1024**3, **kwargs)


class PairedGpuTest(TestCase):
    def test_input_is_ordered_and_gpu_storage_is_copied(self):
        output = media(2)
        with output:
            data = processed(0)
            output(data)
            data.pixels.fill(255)
            output(processed(1))
        self.assertEqual([row[0] for row in output.records], [0, 1])
        np.testing.assert_array_equal(output.planes[1, 0], output.planes[1, 1])
        self.assertFalse(np.array_equal(output.planes[0, 0], output.planes[1, 0]))
        self.assertFalse(output.worker.is_alive())

    def test_duplicate_pair_fails_and_cancels(self):
        output = media(2)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            with output:
                output(processed(0))
                output(processed(0))
        self.assertTrue(output.cancel.is_set())
        self.assertFalse(output.worker.is_alive())

    def test_fixed_fifo_overflow_is_explicit_and_shutdown_joins_worker(self):
        started, resume = Event(), Event()

        class BlockedConverter:
            def __init__(self, *_):
                pass

            def convert(self, _):
                started.set()
                assert resume.wait(2)
                return np.zeros((18, 16), np.uint8)

        output = media(3, capacity=1, converter_factory=BlockedConverter)
        with output:
            output(processed(0))
            try:
                self.assertTrue(started.wait(2))
                output(processed(1))
                with self.assertRaisesRegex(RuntimeError, "queue is full"):
                    output(processed(2))
            finally:
                resume.set()
        self.assertEqual(output.overflow_id, 2)
        self.assertEqual(output.peak, 1)
        self.assertEqual(len(output.records), 2)
        self.assertFalse(output.worker.is_alive())

    def test_encoder_failure_does_not_advance_to_second_stream(self):
        output = media(1)
        with output:
            output(processed(0))
        factory = Mock()
        encoder = Mock()
        encoder.submit_i420.side_effect = RuntimeError("injected encoder failure")

        @contextmanager
        def scoped(*args, **kwargs):
            factory(*args, **kwargs)
            yield encoder

        with TemporaryDirectory() as name, self.assertRaisesRegex(RuntimeError, "injected encoder"):
            output.encode(Path(name), 2000, lambda: None, encoder_factory=scoped)
        self.assertEqual(factory.call_count, 1)

    def test_conversion_failure_propagates_from_worker(self):
        converter = Mock()
        converter.convert.side_effect = RuntimeError("injected conversion failure")
        output = media(1, converter_factory=Mock(return_value=converter))
        with self.assertRaisesRegex(RuntimeError, "Paired output worker failed"):
            with output:
                output(processed(0))
        self.assertFalse(output.worker.is_alive())

    def test_full_matched_lineage_and_mismatched_gpu_timing(self):
        with TemporaryDirectory() as name, patch.object(roll, "SECONDS", 1), patch.object(roll, "FPS", 2):
            root = Path(name)
            pts = frame_pts_ns(1, 2)
            write_rows(root / "camera.csv", ("frame_id", "status", "sensor_ns", "observed_ns"),
                       [(0, "queued", 1, 3), (1, "queued", 2, 4)])
            write_rows(root / "decisions.csv", ("frame_id", "status", "gpu_done_ns", "invalid_fraction"),
                       [(0, "stabilized", 6, 0), (1, "stabilized", 7, 0)])
            writes = [(0, 1, 3, 6, 0, 8, 10), (1, 2, 4, 7, pts, 9, 11)]
            write_rows(root / "paired-frames.csv", PAIR_HEADER, writes)
            for stream in ("raw", "stabilized"):
                write_rows(root / f"{stream}-encoder-input.csv",
                           ("frame_id", "container_pts_ns", "submit_start_ns", "submit_end_ns"),
                           [(0, 0, 12, 15), (1, pts, 14, 17)])
            pairs, masks = native_live.checked_pairs(root)
            self.assertEqual(len(pairs), 2)
            self.assertEqual(masks, [0, 0])
            write_rows(root / "paired-frames.csv", PAIR_HEADER, [writes[0], (1, 2, 4, 8, pts, 9, 11)])
            with self.assertRaisesRegex(ValueError, "source lineage"):
                native_live.checked_pairs(root)

    def test_active_gap_fails_matched_gate_even_without_invalid_gpu_frames(self):
        result = {
            "accounting": {"outcomes": {"invalid": 0, "dropped": 0, "bypassed": 0}, "observed": 600, "expected": 600,
                           "complete_accounting": True, "sequence_missing": 0, "sequence_reversed": 0,
                           "missing_sequence_metadata": 0,
                           "camera": {"fps_or_hz": 30, "non_monotonic": 0, "gaps_over_limit": 0}},
            "scenario": "stationary", "gpu_completed_frames": 600, "steady_processing_fps": 30,
            "max_invalid_fraction": 0, "max_abs_applied_roll_deg": .01,
            "imu": {"continuous_observation": False, "reconciled": True, "active_queue_drops": 0,
                    "non_monotonic": 0, "clipped_gyro_observations": 0, "fps_or_hz": 200},
        }
        self.assertEqual(live_roll.gates(result), [])
        self.assertEqual(live_roll.gates(result | {"matched_optical_workload": True}),
                         ["active IMU continuity failed at the 10 ms boundary"])

    def test_comparison_labels_material_instrumentation_difference(self):
        self.assertFalse(native_live.compare_controls(
            control_metrics(30, 6.6, 200), control_metrics(30, 6.9, 200),
        )["material_difference_observed"])
        self.assertTrue(native_live.compare_controls(
            control_metrics(30, 6.6, 200), control_metrics(29.8, 9.5, 200),
        )["material_difference_observed"])


def control_metrics(fps, interval, imu_hz):
    return {"steady_processing_fps": fps, "peak_process_rss_kib": 3000,
            "imu": {"max_interval_ms": interval, "fps_or_hz": imu_hz},
            "timing_by_phase": {"stream": {"timing": {"sensor_to_gpu_done_ns": {"p95_ms": 500}}}}}


class NativeGpuAuthorizationTest(TestCase):
    def test_missing_or_mismatched_predecessor_seal_is_rejected(self):
        with TemporaryDirectory() as name, redirect_stdout(StringIO()):
            root = Path(name)
            with self.assertRaises(day3.Blocked):
                native_live.prior_stage(root, "reference", {"offset_ns": -3000000})
            inputs = {"context": {"offset_ns": -1000000}, "stage": "baseline", "prior_manifest_sha256": None}
            day3.run_experiment(root / "baseline", "native-gpu-baseline", lambda _: {}, inputs=inputs)
            with self.assertRaisesRegex(ValueError, "Unexpected workload"):
                native_live.prior_stage(root, "reference", {"offset_ns": -3000000})

    def test_unapproved_qualification_is_blocked(self):
        with patch.object(native_live.day3b, "load_evidence") as phase_a, \
                patch.object(native_live.native_screening, "verified_inputs", return_value={}), \
                patch.object(native_live.native_timing.Context, "sealed", return_value=(Path("."), "wrong", {})):
            phase_a.return_value.manifests = {"fit": live_roll.FIT_MANIFEST}
            phase_a.return_value.fit = {"camera_signature": {}}
            with self.assertRaisesRegex(day3.Blocked, "approved raw timing qualification"):
                native_live.approved_inputs(Path("work"), Path("stationary"), Path("timing"))

    def test_motion_needs_approval_before_hardware_and_ready(self):
        with redirect_stdout(StringIO()) as stdout, patch("sys.argv", [
            "native_live", "motion", "--workset", "/workset", "--confirmed", "/confirmed", "--timing", "/timing",
            "--suite", "/requested_output", "--approve-sha256", "other",
        ]), patch.object(native_live, "approved_inputs", return_value=({}, {}, {})), \
                patch.object(native_live, "prior_stage", return_value="actual"), \
                patch.object(day3, "require_pi") as device:
            self.assertEqual(native_live.main(), 2)
            self.assertIn("Technical Lead approval", stdout.getvalue())
            device.assert_not_called()
