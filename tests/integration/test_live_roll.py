"""Host-only simulated live acquisition and GPU ownership tests."""

from contextlib import contextmanager, nullcontext, redirect_stdout
import csv
from io import StringIO
from pathlib import Path
from queue import Full, Queue
from tempfile import TemporaryDirectory
from threading import Event, Thread, get_ident
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from embedded_video_stabilizer import live_roll as live, temporary_rig as roll
from embedded_video_stabilizer.capture import CameraFrame, CameraSource, boottime_ns
from embedded_video_stabilizer.imu.mpu6050 import ImuObservation
from embedded_video_stabilizer.live_roll_media import PairedOutput
from embedded_video_stabilizer.recording import rows

SIZE = (16, 12)
MS = 1_000_000
CROP = (4, 4, 16, 12)
CONFIG = {"rotation_deg": 0, "main": {"size": list(SIZE)}, "sensor": {"mode": "synthetic"}}
BIAS = {"gyro_bias_rad_s": [0., 0., 0.], "provenance": "synthetic fixture"}
IMU_HEADER = ("sample_id", "ready_ns", "read_start_ns", "read_complete_ns", "gx_raw", "gy_raw", "gz_raw",
              "gx_rad_s", "gy_rad_s", "gz_rad_s", "status")


def health():
    return {"temperature": "temp=36.0'C", "throttled": "throttled=0x0"}


class SimulatedRig:
    def __init__(self, *, gap=False, gpu_error=False, overflow=False, wrong_crop=False, realtime=False):
        self.gap = gap
        self.gpu_error = gpu_error
        self.overflow = overflow
        self.wrong_crop = wrong_crop
        self.closed = set()
        self.gpu_ids = []
        self.origin = boottime_ns()+40_000_000 if realtime else boottime_ns()-3_000_000_000
        self.clock_scale = 1e-9 if realtime else 2e-10
        self.epoch = monotonic()+.04
        self.overflow_seen = Event()

    def delay(self, ns: int) -> None:
        if (remaining := self.epoch+ns*self.clock_scale-monotonic()) > 0:
            sleep(remaining)

    @contextmanager
    def camera(self, size, *, fps, capacity, rotate_180, observe, limit_frames, verify_transform):
        source = SimpleNamespace(error=None, captured=0, dropped=0, peak=0, configuration=CONFIG,
                                 pending=Queue(capacity), finished=Event())
        stop = Event()

        def produce():
            try:
                for i in range(limit_frames):
                    tick = roll.frame_pts_ns(i, fps)
                    self.delay(tick)
                    if stop.is_set():
                        break
                    frame = CameraFrame(i, i+10, self.origin+tick, 2000, self.origin+tick+MS,
                                        (0, 0, 8, 8) if self.wrong_crop else CROP,
                                        np.zeros((size[1], size[0], 4), np.uint8))
                    source.captured += 1
                    status = "queued"
                    try:
                        source.pending.put_nowait(frame)
                        source.peak = max(source.peak, source.pending.qsize())
                    except Full:
                        status = "drop_newest"
                        source.dropped += 1
                        self.overflow_seen.set()
                    observe(frame, status)
            except Exception as error:
                source.error = error
            finally:
                source.finished.set()

        task = Thread(target=produce)
        task.start()
        try:
            yield source
        finally:
            stop.set()
            task.join(1)
            if task.is_alive():
                raise AssertionError("camera thread leaked")
            self.closed.add("camera")

    @contextmanager
    def imu(self, target, *_args, **_kwargs):
        pending = Queue(1024)

        def drain():
            while not pending.empty():
                pending.get_nowait()

        source = SimpleNamespace(error=None, dropped=0, captured=0, peak=0, pending=pending, drain_pending=drain,
                                 native_capacity=1024, native_peak=0, native_overflow=False)
        stop = Event()
        with (target / "imu.csv").open("x", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(IMU_HEADER)

            def produce():
                for tick_ms in range(-25, 1_300, 5):
                    if self.gap and 300 <= tick_ms < 320:
                        continue
                    tick = tick_ms*MS
                    self.delay(tick)
                    if stop.is_set():
                        return
                    ready = self.origin+tick
                    count = int(50*np.sin(tick_ms/83))
                    sample = ImuObservation(source.captured, ready, ready+10, ready+20,
                                            (0, 0, 16384, 0, 0, count, 0))
                    pending.put_nowait(sample)
                    writer.writerow((sample.sample_id, ready, ready+10, ready+20, 0, count, 0,
                                     *sample.omega_rad_s, "queued"))
                    source.captured += 1
                    source.peak = max(source.peak, pending.qsize())

            task = Thread(target=produce)
            task.start()
            try:
                yield source
            finally:
                stop.set()
                task.join(1)
                if task.is_alive():
                    raise AssertionError("IMU thread leaked")
                self.closed.add("imu")

    @contextmanager
    def gpu(self, _library, _size, *, require_v3d):
        assert require_v3d
        owner = get_ident()

        def process(frame, request, *, frame_id):
            assert get_ident() == owner
            self.gpu_ids.append(frame_id)
            if self.overflow and len(self.gpu_ids) == 1:
                assert self.overflow_seen.wait(1), "capture did not advance concurrently with blocked GPU"
            if self.gpu_error:
                raise RuntimeError("synthetic GPU worker failure")
            output = frame.copy()
            output[..., 3] = 255
            return output, SimpleNamespace(frame_id=frame_id, upload_submit_ns=1, draw_submit_ns=2, readback_ns=3)

        try:
            yield SimpleNamespace(renderer="synthetic V3D contract fixture", graphics_info="synthetic", process=process)
        finally:
            assert get_ident() == owner
            self.closed.add("gpu")


class LiveRollTest(TestCase):
    def test_matched_mode_pairs_live_worker_outputs_with_their_camera_frames(self):
        rig = SimulatedRig(realtime=True)
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()), patch.object(roll, "SIZE", SIZE), \
                patch.object(roll, "SECONDS", 1), patch.object(live, "startup_bias", return_value=BIAS):
            target = Path(tmp)
            fit = {"offset_ns": -3_000_000, "axis_in_imu": [0., 1., 0.],
                   "camera_signature": roll.stream_signature(0, CONFIG, str(CROP))}
            with PairedOutput(SIZE, 30, 30, memory_available=1024**3) as output:
                report = live.execute(target, "stationary", fit, Path("synthetic-warp"), health_read=health,
                                      gpu_factory=rig.gpu, camera_factory=rig.camera, imu_factory=rig.imu,
                                      gpu_dispatch="worker", native_imu_library=Path("synthetic-imu"),
                                      matched_optical_workload=True, processed_output=output, check_output=output.check)
            self.assertEqual(report["gpu_completed_frames"], 30, report)
            self.assertEqual([row[0] for row in output.records], rig.gpu_ids)
            camera = list(rows(target / "camera.csv"))
            decisions = list(rows(target / "decisions.csv"))
            self.assertEqual([row[1] for row in output.records], [int(row["sensor_ns"]) for row in camera])
            self.assertEqual([row[3] for row in output.records], [int(row["gpu_done_ns"]) for row in decisions])
            self.assertEqual(rig.closed, {"camera", "imu", "gpu"})

    def run_simulation(self, target, scenario="stationary", *, diagnostic=None, imu_timing=False,
                       gpu_dispatch="inline", **faults):
        rig = SimulatedRig(realtime=diagnostic == "imu-only", **faults)
        with redirect_stdout(StringIO()), patch.object(roll, "SIZE", SIZE), patch.object(live, "startup_bias", return_value=BIAS), \
                patch.dict(live.SCENARIOS, stationary=(32, "preflight", "")):
            fit = {"offset_ns": -1_000_000, "axis_in_imu": [0., 1., 0.],
                   "camera_signature": roll.stream_signature(0, CONFIG, str(CROP))}
            report = live.execute(target, scenario, fit, Path("synthetic-library"), health_read=health,
                                  gpu_factory=rig.gpu, camera_factory=rig.camera, imu_factory=rig.imu,
                                  diagnostic=diagnostic, imu_timing=imu_timing, gpu_dispatch=gpu_dispatch)
        expected = {"imu"} if diagnostic == "imu-only" else {"camera", "imu"}
        if diagnostic not in ("imu-only", "camera-imu"):
            expected.add("gpu")
        self.assertEqual(rig.closed, expected)
        return rig, report

    def test_metadata_preflight_with_live_producers(self):
        with TemporaryDirectory() as directory:
            rig, result = self.run_simulation(Path(directory), "preflight")
            self.assertEqual(result["acceptance"], "PASS", result)
            self.assertEqual(result["accounting"]["outcomes"]["bypassed"], 15)
            self.assertEqual(rig.gpu_ids, [])

    def test_async_live_stream_applies_gpu_requests_and_drains(self):
        with TemporaryDirectory() as directory:
            target = Path(directory)
            rig, result = self.run_simulation(target)
            self.assertEqual(result["acceptance"], "PASS", result)
            self.assertEqual(rig.gpu_ids, list(range(32)))
            self.assertEqual(result["gpu_completed_frames"], 32)
            self.assertEqual(result["accounting"]["outcomes"]["dropped"], 0)
            decisions = list(rows(target / "decisions.csv"))
            self.assertEqual(decisions[0]["lookahead_sensor_span_ns"], "500000000")
            self.assertEqual(decisions[-1]["lookahead_sensor_span_ns"], "0")
            self.assertEqual(decisions[-1]["phase"], "tail")
            self.assertGreater(result["max_abs_applied_roll_deg"], 0)
            self.assertEqual(result["timing_by_phase"]["stream"]["stabilized_frames"], 17)
            self.assertEqual(result["timing_by_phase"]["tail"]["stabilized_frames"], 15)
            self.assertIsNotNone(result["timing_by_phase"]["tail"]["timing"]["sensor_to_gpu_done_ns"]["max_ms"])
            self.assertNotIn("max_ms", result["timing"]["sensor_to_gpu_done_ns"])

    def test_matched_imu_only_and_camera_without_gpu_collect_no_gpu_frames(self):
        for mode in ("imu-only", "camera-imu"):
            with self.subTest(mode=mode), TemporaryDirectory() as directory:
                target = Path(directory)
                rig, result = self.run_simulation(target, diagnostic=mode, imu_timing=True)
                self.assertEqual(result["acceptance"], "PASS", result)
                self.assertEqual(rig.gpu_ids, [])
                self.assertEqual(result["gpu_completed_frames"], 0)
                self.assertGreater(result["imu_dispatch_trace"]["retained"], 0)
                self.assertEqual(result["imu_dispatch_trace"]["evicted"], 0)
                self.assertTrue((target / "imu-dispatch.csv").is_file())
                if mode == "imu-only":
                    self.assertIsNone(result["accounting"]["observation_window_ns"])
                    self.assertAlmostEqual(np.diff(result["imu_observation_window_ns"])[0]/1e9, 32/30, places=6)
                else:
                    self.assertEqual(result["accounting"]["outcomes"]["bypassed"], 32)

    def test_diagnostic_gpu_report_does_not_replace_stationary_gate(self):
        with TemporaryDirectory() as directory:
            _rig, result = self.run_simulation(Path(directory), diagnostic="camera-imu-gpu", gap=True)
            self.assertEqual(result["acceptance"], "PASS", result)
            self.assertIn("unstabilized camera outcomes", result["b04_2_gates_failed"])
            self.assertGreater(result["accounting"]["outcomes"]["invalid"], 0)

    def test_worker_keeps_recovery_order_and_accounts_for_invalid_frame(self):
        with TemporaryDirectory() as directory:
            rig, result = self.run_simulation(Path(directory), gap=True, gpu_dispatch="worker", imu_timing=True)
            self.assertEqual(result["acceptance"], "FAIL")
            self.assertTrue(result["accounting"]["complete_accounting"])
            self.assertEqual(result["accounting"]["outcomes"]["invalid"], 1)
            self.assertEqual(rig.gpu_ids, [i for i in range(32) if i != 9])
            self.assertFalse(result["gpu_work_queue"]["overflow"])

    def test_worker_failure_and_fifo_overflow_preserve_terminal_outcomes(self):
        with TemporaryDirectory() as directory:
            _, result = self.run_simulation(Path(directory), gpu_dispatch="worker", gpu_error=True)
            self.assertEqual(result["acceptance"], "FAIL")
            self.assertEqual(result["accounting"]["reasons"]["gpu_failure"], 1)
            self.assertTrue(result["accounting"]["complete_accounting"])

        entered = Event()
        release = Event()
        output = StringIO()
        pixels = np.zeros((12, 16, 4), np.uint8)
        pixels[..., 3] = 255
        geometry = live.RollStream(SIZE, (1, 0, 0), (0, 0, 0), 0, lambda _: None).geometry
        request = geometry.request((1, 0, 0, 0), (1, 0, 0, 0))

        def process(_pixels, _request, *, frame_id):
            entered.set()
            self.assertTrue(release.wait(1))
            return pixels, SimpleNamespace(frame_id=frame_id, upload_submit_ns=0, draw_submit_ns=0, readback_ns=0)

        def decision(frame_id, status="stabilized", reason=""):
            frame = live.RollFrame(frame_id, 1, 2, pixels)
            return live.RollDecision(frame, status, reason, request=request, lookahead_sensor_ns=1, lookahead_observed_ns=2)

        worker = live.GpuDispatch(
            lambda: nullcontext(SimpleNamespace(renderer="fake", graphics_info="fake", process=process)),
            csv.writer(output), None, Event(), capacity=1,
        )
        with self.assertRaisesRegex(RuntimeError, "fixed capacity"):
            with worker:
                worker(decision(0))
                try:
                    self.assertTrue(entered.wait(1))
                    worker(decision(1))
                    worker(decision(2, "invalid", "imu_discontinuity"))
                finally:
                    release.set()
        records = list(csv.reader(StringIO(output.getvalue())))
        self.assertEqual([int(row[0]) for row in records], [0, 1, 2])
        self.assertEqual(records[-1][1:3], ["invalid", "imu_discontinuity"])

    def test_gap_frames_invalid_and_regular_processing_recovers(self):
        with TemporaryDirectory() as directory:
            target = Path(directory)
            rig, result = self.run_simulation(target, gap=True)
            self.assertEqual(result["acceptance"], "FAIL")
            decisions = list(rows(target / "decisions.csv"))
            self.assertTrue(any(row["reason"] == "imu_discontinuity" for row in decisions))
            self.assertGreater(result["imu"]["intervals_at_or_over_10ms"], 0)
            self.assertEqual(rig.gpu_ids[-1], 31)
            self.assertIn(0, rig.gpu_ids)

    def test_gpu_failure_preserves_truthful_accounting_and_releases_resources(self):
        with TemporaryDirectory() as directory:
            rig, result = self.run_simulation(Path(directory), gpu_error=True)
            self.assertEqual(rig.gpu_ids, [0])
            self.assertEqual(result["acceptance"], "FAIL")
            self.assertIn("synthetic GPU worker failure", result["failure"])
            self.assertEqual(result["gpu_completed_frames"], 0)
            self.assertTrue(result["accounting"]["complete_accounting"])
            self.assertEqual(result["accounting"]["reasons"]["gpu_failure"], 1)
            self.assertGreater(result["accounting"]["reasons"]["run_aborted"], 0)

    def test_capture_remains_independent_under_gpu_buffer_exhaustion(self):
        with TemporaryDirectory() as directory:
            _rig, result = self.run_simulation(Path(directory), overflow=True)
            self.assertEqual(result["acceptance"], "FAIL")
            self.assertTrue(result["accounting"]["complete_accounting"])
            self.assertGreater(result["accounting"]["reasons"]["camera_ingress_full"], 0)
            self.assertEqual(result["capture_queue_peak"], live.CAPTURE_QUEUE)

    def test_wrong_crop_blocks_every_gpu_frame(self):
        with TemporaryDirectory() as directory:
            rig, result = self.run_simulation(Path(directory), wrong_crop=True)
            self.assertEqual(result["acceptance"], "FAIL")
            self.assertEqual(rig.gpu_ids, [])
            self.assertIn("crop", result["failure"])

    def test_unexpected_negotiated_transform_stops_before_camera_start(self):
        picam = Mock()
        picam.camera_configuration.return_value = {
            "transform": SimpleNamespace(hflip=True, vflip=True, transpose=False),
        }
        modules = {
            "libcamera": SimpleNamespace(Transform=Mock()),
            "picamera2": SimpleNamespace(MappedArray=object, Picamera2=lambda: picam, Preview=object),
        }
        with patch.dict("sys.modules", modules):
            with self.assertRaisesRegex(RuntimeError, "Active libcamera transform"):
                with CameraSource(SIZE, fps=30, capacity=2, rotate_180=False, observe=lambda *_: None,
                                  limit_frames=15, verify_transform=True):
                    self.fail("unexpected camera start")
        picam.start.assert_not_called()
        picam.close.assert_called_once()

    def test_monitor_trips_at_exact_threshold_or_new_latch(self):
        for sample in ({"temperature": "temp=70.0'C", "throttled": "throttled=0x0"},
                       {"temperature": "temp=42.0'C", "throttled": "throttled=0x10000"}):
            with self.subTest(sample=sample), TemporaryDirectory() as directory:
                observations = iter((health(), sample))
                monitor = live.ThermalMonitor(Path(directory)/"thermal.csv", lambda: next(observations), .002)
                with monitor:
                    self.assertTrue(monitor.stop.wait(.5))
                    with self.assertRaisesRegex(RuntimeError, "Pi health stop"):
                        monitor.check()
                self.assertFalse(monitor.thread.is_alive())

    def test_confirmation_guard_on_host(self):
        with patch("sys.argv", ["live_roll", "preflight", "/invalid", "/invalid", "--library", "/invalid",
                                "--calibration", "c", "--fit", "f", "--evaluation", "e", "--reference", "o"]), \
                patch.object(live.day3, "require_pi", side_effect=live.day3.Blocked("synthetic host guard")), \
                patch.object(live, "execute") as execute, redirect_stdout(StringIO()):
            self.assertEqual(live.main(), 2)
            execute.assert_not_called()
