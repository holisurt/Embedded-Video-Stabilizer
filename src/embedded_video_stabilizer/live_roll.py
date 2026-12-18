"""Operator-only Experimental Live Roll on the accepted Prototype V1 profile."""

import argparse
from collections import Counter, deque
from collections.abc import Callable
from contextlib import nullcontext
import csv
from dataclasses import dataclass
from math import atan2, degrees, isfinite
from pathlib import Path
from queue import Empty, Full, Queue
from resource import RUSAGE_SELF, getrusage
import subprocess
from threading import Event, Thread
from time import monotonic, perf_counter_ns

import numpy as np
from numpy.typing import NDArray

from embedded_video_stabilizer import day3, day3b, temporary_rig as roll
from embedded_video_stabilizer.capture import CameraFrame, CameraSource, boottime_ns
from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.imu.live_capture import gc_trace, logged_imu, observation_writer, startup_bias
from embedded_video_stabilizer.imu.mpu6050 import ImuObservation, Mpu6050Source
from embedded_video_stabilizer.live import summarize_imu_csv
from embedded_video_stabilizer.recording import read_json, rows, write_json
from embedded_video_stabilizer.roll_stream import RollDecision, RollFrame, RollStream
from embedded_video_stabilizer.telemetry import cpu_seconds, intervals, percentiles_ns, pi_health

LABEL = "EXPERIMENTAL LIVE ROLL"
FIT_MANIFEST = "87a36e16dfce6cc283d9591e0cbda1c9395f5d9a0fa732f183ffe5d66778f4f6"
CAPTURE_QUEUE = 6
FRAME_CAPACITY = 24
IMU_POSE_CAPACITY = 192
TEMP_LIMIT_C = 70
DIAGNOSTIC_MODES = ("imu-only", "camera-imu", "camera-imu-gpu")
DISPATCH_TRACE_CAPACITY = 4096
SCREENING_TRACE_CAPACITY = 16384
GPU_WORK_CAPACITY = 18
SCENARIOS = {
    "preflight": (15, None, "Hold stationary throughout startup bias and the 15-frame metadata probe."),
    "stationary": (8*roll.FPS, "preflight", "Hold stationary throughout startup bias and the 8-second GPU run."),
    "roll": (12*roll.FPS, "stationary", "Hold still at startup. Roll gently at BEGIN_GENTLE_ROLL, then hold still at STOP_MOTION."),
    "sustain": (60*roll.FPS, "roll", "Hold stationary throughout startup bias and the 60-second throughput run."),
}
DURATION_COLUMNS = ("sensor_to_gpu_done_ns", "callback_to_gpu_start_ns", "callback_to_gpu_done_ns",
                    "lookahead_sensor_span_ns", "lookahead_callback_span_ns", "warp_call_ns",
                    "upload_submit_ns", "draw_submit_ns", "readback_ns")
DECISION_EXTRA = ("gpu_start_ns", "gpu_done_ns", *DURATION_COLUMNS,
                  "invalid_fraction", "correction_deg", "forward_homography")


def record_unprocessed(writer, frame_id: int, status: str, reason: str, phase: str) -> None:
    writer.writerow((frame_id, status, reason, phase, *(("",) * len(DECISION_EXTRA))))


class ThermalMonitor:
    """Sample Pi telemetry separately from the capture and processing lanes."""

    def __init__(self, target: Path, read: Callable[[], dict] = pi_health, period_s: float = 1.0) -> None:
        self.target = target
        self.read = read
        self.period_s = period_s
        self.stop = Event()
        self.done = Event()
        self.error: str | None = None
        self.initial_flags: int | None = None
        self.peak_c: float | None = None
        self.final_flags: int | None = None
        self.new_flags = 0
        self.samples = 0

    def __enter__(self):
        try:
            self.file = self.target.open("x", newline="")
            self.writer = csv.writer(self.file)
            self.writer.writerow(("observed_boottime_ns", "temperature_c", "throttled", "new_flags", "error"))
            self.sample()
            self.check()
            self.thread = Thread(target=self.monitor, name="live-roll-thermal", daemon=True)
            self.thread.start()
        except BaseException:
            if hasattr(self, "file"):
                self.file.close()
            raise
        return self

    def sample(self) -> None:
        temperature, flags = None, None
        try:
            health = self.read()
            temperature = float((health["temperature"] or "").removeprefix("temp=").removesuffix("'C"))
            flags = int((health["throttled"] or "").removeprefix("throttled="), 16)
            if not isfinite(temperature) or flags < 0:
                raise ValueError("Invalid Pi health values")
            if self.initial_flags is None:
                self.initial_flags = flags
            self.final_flags = flags
            self.new_flags |= flags & ~self.initial_flags & 0xF0000
            self.peak_c = max(temperature, self.peak_c if self.peak_c is not None else temperature)
            self.samples += 1
            if temperature >= TEMP_LIMIT_C or flags & 0xF or self.new_flags:
                self.error = f"Pi health stop at {temperature:.1f} C, flags {flags:#x}, newly latched {self.new_flags:#x}"
        except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
            self.error = f"Pi telemetry unavailable: {error}"
        self.writer.writerow((boottime_ns(), temperature, flags, self.new_flags, self.error or ""))
        self.file.flush()
        if self.error:
            self.stop.set()

    def monitor(self) -> None:
        try:
            while not self.done.wait(self.period_s) and not self.stop.is_set():
                self.sample()
        except OSError as error:
            self.error = f"Pi telemetry recording failed: {error}"
            self.stop.set()

    def check(self) -> None:
        if self.error:
            if self.initial_flags is None:
                raise day3.Blocked(self.error)
            raise RuntimeError(self.error)

    def __exit__(self, *_exc) -> None:
        self.done.set()
        self.thread.join(5)
        try:
            if self.thread.is_alive():
                raise RuntimeError("Pi health monitor did not stop")
            if not self.stop.is_set():
                self.sample()
        finally:
            self.file.close()

    def summary(self) -> dict:
        return {"initial_flags": self.initial_flags, "final_flags": self.final_flags, "new_flags": self.new_flags,
                "sampled_peak_c": self.peak_c, "samples": self.samples, "error": self.error}


@dataclass(frozen=True)
class ProcessedRollFrame:
    """Borrowed BGRA output on the GPU owner thread, valid until its next process call."""

    source: RollFrame
    pixels: NDArray[np.uint8]
    completion_boottime_ns: int


class LiveRollSink:
    def __init__(self, writer, gpu: NativeWarp | None, output: Callable[[ProcessedRollFrame], None] | None = None,
                 stop: Event | None = None) -> None:
        self.writer = writer
        self.gpu = gpu
        self.output = output
        self.stop = stop
        self.tail = False

    def __call__(self, decision: RollDecision) -> None:
        frame = decision.frame
        phase = "tail" if self.tail else "stream"
        if decision.status != "stabilized":
            record_unprocessed(self.writer, frame.frame_id, decision.status, decision.reason, phase)
            return
        if self.gpu is None:
            record_unprocessed(self.writer, frame.frame_id, "bypassed", "diagnostic_gpu_disabled", phase)
            return
        if self.stop is not None and self.stop.is_set():
            raise RuntimeError("Pi health stop before GPU submission")
        request = decision.request
        assert request is not None and decision.lookahead_sensor_ns is not None and decision.lookahead_observed_ns is not None
        start = boottime_ns()
        warp_clock = perf_counter_ns()
        try:
            pixels = frame.pixels if frame.warp_pixels is None else frame.warp_pixels
            output, timing = self.gpu.process(pixels, request, frame_id=frame.frame_id)
            if timing.frame_id != frame.frame_id:
                raise RuntimeError("Native warp returned a mismatched source ID")
        except (RuntimeError, ValueError, OSError) as error:
            record_unprocessed(self.writer, frame.frame_id, "invalid", "gpu_failure", phase)
            raise RuntimeError("Live GPU processing failed") from error
        warp_ns = perf_counter_ns()-warp_clock
        done = boottime_ns()
        matrix = request.source_to_output
        invalid = np.count_nonzero(output[..., 3] != 255)/output[..., 3].size
        self.writer.writerow((frame.frame_id, "stabilized", "", phase, start, done, done-frame.sensor_ns,
                              start-frame.observed_ns, done-frame.observed_ns, decision.lookahead_sensor_ns-frame.sensor_ns,
                              decision.lookahead_observed_ns-frame.observed_ns, warp_ns, timing.upload_submit_ns,
                              timing.draw_submit_ns, timing.readback_ns, invalid, degrees(atan2(matrix[1, 0], matrix[0, 0])),
                              " ".join(str(value) for value in matrix.flat)))
        if self.output is not None:
            self.output(ProcessedRollFrame(frame, output, done))


class GpuDispatch:
    """Bounded FIFO with one EGL and decision-ledger owner."""

    def __init__(self, make_gpu, writer, output, health_stop: Event, capacity: int = GPU_WORK_CAPACITY) -> None:
        self.make_gpu = make_gpu
        self.writer = writer
        self.output = output
        self.health_stop = health_stop
        self.queue: Queue[tuple[RollDecision, bool, int]] = Queue(capacity)
        self.ready = Event()
        self.closing = Event()
        self.cancel = Event()
        self.failure: Exception | None = None
        self.overflow: tuple[RollDecision, bool] | None = None
        self.tail = False
        self.peak = self.max_queue_wait_ns = 0

    def __enter__(self):
        self.worker = Thread(target=self.run, name="live-roll-gpu")
        self.worker.start()
        try:
            self.ready.wait()
            self.check()
        except BaseException:
            self.cancel.set()
            self.closing.set()
            self.worker.join()
            raise
        return self

    def check(self) -> None:
        if self.failure is not None:
            raise RuntimeError("GPU dispatch worker failed") from self.failure

    def __call__(self, decision: RollDecision) -> None:
        self.check()
        try:
            self.queue.put_nowait((decision, self.tail, boottime_ns()))
        except Full as error:
            self.overflow = decision, self.tail
            raise RuntimeError("GPU dispatch FIFO reached its fixed capacity") from error
        self.peak = max(self.peak, self.queue.qsize())

    def discard(self, decision: RollDecision, tail: bool, reason: str) -> None:
        status = decision.status if decision.status != "stabilized" else "dropped"
        record_unprocessed(self.writer, decision.frame.frame_id, status, decision.reason or reason,
                           "tail" if tail else "stream")

    def run(self) -> None:
        try:
            with self.make_gpu() as gpu:
                self.renderer, self.graphics_info = gpu.renderer, gpu.graphics_info
                self.ready.set()
                sink = LiveRollSink(self.writer, gpu, self.output)
                while not (self.closing.is_set() and self.queue.empty()):
                    try:
                        decision, tail, enqueued_ns = self.queue.get(timeout=.005)
                    except Empty:
                        continue
                    self.max_queue_wait_ns = max(self.max_queue_wait_ns, boottime_ns()-enqueued_ns)
                    if self.cancel.is_set() or self.health_stop.is_set():
                        self.discard(decision, tail, "gpu_dispatch_cancelled")
                        continue
                    sink.tail = tail
                    try:
                        sink(decision)
                    except Exception as error:
                        self.failure = error
                        self.cancel.set()
                if self.overflow is not None:
                    self.discard(*self.overflow, "gpu_dispatch_full")
        except Exception as error:
            if self.failure is None:
                self.failure = error
        finally:
            self.ready.set()

    def __exit__(self, exc_type, *_exc) -> None:
        if exc_type is not None:
            self.cancel.set()
        self.closing.set()
        self.worker.join()
        if exc_type is None:
            self.check()


def ingest_imu(stream: RollStream | None, imu: Mpu6050Source, *, wait_s: float = 0,
               dispatch: Callable[[ImuObservation, int], None] | None = None) -> None:
    for index in range(32):
        try:
            sample = imu.pending.get(timeout=wait_s) if index == 0 and wait_s else imu.pending.get_nowait()
        except Empty:
            return
        if not sample.ready_observed_ns <= sample.read_start_ns <= sample.read_complete_ns:
            raise ValueError("Invalid MPU6050 readiness and burst timing")
        if dispatch is not None:
            dispatch(sample, boottime_ns())
        if stream is not None:
            clipped = any(value in (-32768, 32767) for value in sample.raw_counts[4:])
            stream.push_imu(sample.sample_id, sample.ready_observed_ns, sample.omega_rad_s, valid=not clipped)


def verify_camera(configuration: dict, frame: CameraFrame, signature: dict) -> None:
    roll.validate_camera_frame(frame, frame.frame_id, None)
    actual = roll.stream_signature(configuration["rotation_deg"], configuration, str(frame.scaler_crop))
    if actual != signature:
        raise ValueError(f"Live camera signature differs from the accepted fit: {actual}")


def drive_camera(camera: CameraSource, imu: Mpu6050Source, stream: RollStream | None, signature: dict,
                 check_health: Callable[[], None], decision_writer,
                 dispatch: Callable[[ImuObservation, int], None] | None = None, *, optical_tail: bool = False,
                 prepare_frame: Callable[[CameraFrame], RollFrame] | None = None) -> None:
    """Drive both source queues from the EGL owner. Producers never wait on GPU calls."""
    deadline = monotonic()+3
    while True:
        check_health()
        if camera.error is not None or imu.error is not None:
            raise RuntimeError("Live sensor acquisition failed") from (camera.error or imu.error)
        if stream is not None or dispatch is not None:
            ingest_imu(stream, imu, dispatch=dispatch)
        else:
            imu.drain_pending()
        if camera.finished.is_set() and camera.pending.empty():
            break
        try:
            frame = camera.pending.get(timeout=.005)
        except Empty:
            if monotonic() >= deadline:
                raise TimeoutError("Live camera stalled")
            continue
        deadline = monotonic()+3
        verify_camera(camera.configuration, frame, signature)
        if stream is None:
            record_unprocessed(decision_writer, frame.frame_id, "bypassed", "preflight_metadata_only", "probe")
        else:
            source = (prepare_frame(frame) if prepare_frame is not None else
                      RollFrame(frame.frame_id, frame.sensor_timestamp_ns, frame.host_observation_ns, frame.pixels))
            stream.push_frame(source)
    if stream is not None:
        deadline = monotonic()+.25
        while (stream.waiting or optical_tail) and monotonic() < deadline:
            check_health()
            if imu.error is not None:
                raise RuntimeError("Live IMU tail acquisition failed") from imu.error
            ingest_imu(stream, imu, wait_s=.01, dispatch=dispatch)


def reconcile(target: Path, expected: int, *, aborted: bool) -> tuple[dict, list[dict]]:
    """Join sealed numeric ledgers after capture. Upstream source drops have no GPU decision."""
    captured = list(rows(target / "camera.csv"))
    decisions = list(rows(target / "decisions.csv"))
    by_id = {int(row["frame_id"]): row for row in decisions}
    complete_capture = (len({int(row["frame_id"]) for row in captured}) == len(captured)
                        and all(int(row["frame_id"]) == i for i, row in enumerate(captured)))
    consistent = len(by_id) == len(decisions) and set(by_id) <= {int(row["frame_id"]) for row in captured}
    counters = Counter(dict.fromkeys(("stabilized", "bypassed", "invalid", "dropped"), 0))
    reasons: Counter[str] = Counter()
    with (target / "accounting.csv").open("x", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("frame_id", "sensor_ns", "status", "reason"))
        for row in captured:
            decision = by_id.get(int(row["frame_id"]))
            if row["status"] == "drop_newest":
                status, reason = "dropped", "camera_ingress_full"
                consistent &= decision is None
            elif decision is None:
                status, reason = "dropped", "run_aborted" if aborted else "unaccounted"
                consistent &= aborted
            else:
                status, reason = decision["status"], decision["reason"]
            counters[status] += 1
            if reason:
                reasons[reason] += 1
            writer.writerow((row["frame_id"], row["sensor_ns"], status, reason))
    times = [int(row["sensor_ns"]) for row in captured]
    observed = [int(row["observed_ns"]) for row in captured]
    seq = [int(row["sequence"]) for row in captured if row["sequence"]]
    steps = [b-a for a, b in zip(seq, seq[1:])]
    return {
        "expected": expected, "observed": len(captured), "complete_accounting": bool(complete_capture and consistent),
        "outcomes": dict(counters), "reasons": dict(reasons), "camera": intervals(times, gap_ns=roll.FRAME_GAP_NS),
        "sequence_missing": sum(max(0, step-1) for step in steps),
        "sequence_reversed": sum(step <= 0 for step in steps),
        "missing_sequence_metadata": len(captured)-len(seq),
        "observation_window_ns": [observed[0], observed[-1]] if observed else None,
        "max_camera_copy_ns": max((int(row["copy_ns"]) for row in captured), default=0),
    }, decisions


def execute(target: Path, scenario: str, fit: dict, library: Path, *,
            health_read: Callable[[], dict] = pi_health, gpu_factory=NativeWarp, camera_factory=CameraSource,
            imu_factory=logged_imu, processed_output: Callable[[ProcessedRollFrame], None] | None = None,
            diagnostic: str | None = None, imu_timing: bool = False, gpu_dispatch: str = "inline",
            native_imu_library: Path | None = None, screening: bool = False,
            matched_optical_workload: bool = False, check_output: Callable[[], None] | None = None) -> dict:
    if diagnostic is not None and (scenario != "stationary" or diagnostic not in DIAGNOSTIC_MODES):
        raise ValueError("IMU diagnostics use the matched stationary workload")
    imu_only = diagnostic == "imu-only"
    scenario_frames = 0 if imu_only else SCENARIOS[scenario][0]
    if matched_optical_workload:
        if diagnostic is not None or scenario not in ("stationary", "roll") or native_imu_library is None or gpu_dispatch != "worker":
            raise ValueError("Matched optical runs require native acquisition and the GPU dispatch worker")
        scenario_frames = roll.SECONDS * roll.FPS
    signature = fit["camera_signature"]
    config = roll.roll_config()
    monitor = ThermalMonitor(target / "thermal.csv", health_read)
    failure, status = None, "PASS"
    camera = imu = stream = bias = gpu_info = None
    started, cpu_started = monotonic(), cpu_seconds()
    boundaries = {}
    diagnostic_window = None
    dispatch_entries = deque(maxlen=SCREENING_TRACE_CAPACITY if screening else DISPATCH_TRACE_CAPACITY)
    dispatch_count = 0

    def record_dispatch(sample: ImuObservation, dequeued_ns: int) -> None:
        nonlocal dispatch_count
        dispatch_count += 1
        dispatch_entries.append((sample.sample_id, sample.read_complete_ns, dequeued_ns, sample.ready_observed_ns))

    dispatch = record_dispatch if imu_timing else None
    gpu_worker = None
    try:
        with (target / "camera.csv").open("x", newline="") as cf, (target / "decisions.csv").open("x", newline="") as df:
            camera_writer = csv.writer(cf)
            camera_writer.writerow(("frame_id", "sequence", "sensor_ns", "observed_ns", "exposure_us", "scaler_crop",
                                    "copy_ns", "status", "cue"))
            decision_writer = csv.writer(df)
            decision_writer.writerow(("frame_id", "status", "reason", "phase", *DECISION_EXTRA))
            def make_gpu():
                return gpu_factory(library, roll.SIZE, require_v3d=True)

            if diagnostic in ("imu-only", "camera-imu"):
                backend = nullcontext(None)
            elif gpu_dispatch == "worker":
                gpu_worker = GpuDispatch(make_gpu, decision_writer, processed_output, monitor.stop)
                backend = gpu_worker
            else:
                backend = make_gpu()

            def check_work() -> None:
                monitor.check()
                if gpu_worker is not None:
                    gpu_worker.check()
                if check_output is not None:
                    check_output()

            with monitor, backend as gpu, gc_trace(target / "gc.csv", imu_timing), \
                    observation_writer(camera_writer, True) as emit:
                if gpu is not None:
                    gpu_info = {"renderer": gpu.renderer, "graphics": gpu.graphics_info}
                verified = Event()
                sink = gpu_worker if gpu_worker is not None else LiveRollSink(
                    decision_writer, gpu, output=processed_output, stop=monitor.stop,
                )
                start, end = (4, 16) if matched_optical_workload else (3, 9)
                cues = {start*roll.FPS: "BEGIN_GENTLE_ROLL", end*roll.FPS: "STOP_MOTION"} if scenario == "roll" else {}

                def record(frame: CameraFrame, acquisition_status: str) -> None:
                    cue = cues.get(frame.frame_id, "") if verified.is_set() and not monitor.stop.is_set() else ""
                    emit((frame.frame_id, frame.camera_sequence, frame.sensor_timestamp_ns, frame.host_observation_ns,
                          frame.exposure_us, frame.scaler_crop, frame.copy_ns, acquisition_status, cue))
                    if str(frame.scaler_crop) != signature["scaler_crop"]:
                        raise ValueError("Live camera crop changed from the accepted fit")
                    if cue:
                        print(f"CUE {cue}", flush=True)

                imu_options = {"native_library": native_imu_library} if native_imu_library is not None else {}
                with imu_factory(target, config["imu"], timing=imu_timing, batch=True,
                                 detailed_timing=imu_timing, **imu_options) as imu:
                    boundaries["imu_enter_return_ns"] = boottime_ns()
                    print("CUE BIAS_STATIONARY", flush=True)
                    bias = startup_bias(imu, monitor.stop, f"Prototype V1 live {scenario}")
                    monitor.check()
                    if bias is None or imu.dropped:
                        raise RuntimeError("Fresh stationary bias was interrupted or lost IMU observations")
                    boundaries["stationary_bias_pass_ns"] = boottime_ns()
                    write_json(target / "bias.json", bias)
                    if scenario != "preflight" and not imu_only:
                        stream = RollStream(roll.SIZE, fit["axis_in_imu"], bias["gyro_bias_rad_s"], fit["offset_ns"], sink,
                                            lookahead=roll.LOOKAHEAD_FRAMES, strength=roll.SMOOTHING_STRENGTH,
                                            zoom=roll.CROP_ZOOM, frame_capacity=FRAME_CAPACITY, imu_capacity=IMU_POSE_CAPACITY)
                    print("CUE START_STATIONARY", flush=True)
                    boundaries["workload_enter_ns"] = boottime_ns()
                    if imu_only:
                        start_ns = boottime_ns()
                        end_ns = start_ns + SCENARIOS[scenario][0]*1_000_000_000//roll.FPS
                        diagnostic_window = (start_ns, end_ns)
                        while (remaining_ns := end_ns-boottime_ns()) > 0:
                            monitor.check()
                            if imu.error is not None:
                                raise RuntimeError("IMU-only diagnostic acquisition failed") from imu.error
                            ingest_imu(None, imu, wait_s=min(.005, remaining_ns/1e9), dispatch=dispatch)
                    else:
                        with camera_factory(roll.SIZE, fps=roll.FPS, capacity=CAPTURE_QUEUE, rotate_180=False, observe=record,
                                            limit_frames=scenario_frames, verify_transform=True) as camera:
                            boundaries["camera_enter_return_ns"] = boottime_ns()
                            actual = roll.stream_signature(camera.configuration["rotation_deg"], camera.configuration,
                                                           signature["scaler_crop"])
                            write_json(target / "camera-configuration.json", camera.configuration)
                            if actual != signature:
                                raise ValueError(f"Negotiated live camera profile differs from the accepted fit: {actual}")
                            verified.set()
                            drive_camera(camera, imu, stream, signature, check_work, decision_writer, dispatch,
                                         optical_tail=matched_optical_workload)
                            boundaries["camera_close_enter_ns"] = boottime_ns()
                        boundaries["camera_close_return_ns"] = boottime_ns()
                    print("CUE CAPTURE_FINISHED", flush=True)
                    boundaries["imu_close_enter_ns"] = boottime_ns()
                boundaries["imu_and_writer_close_return_ns"] = boottime_ns()
                if imu.error is not None or (camera is not None and camera.error is not None):
                    raise RuntimeError("Live sensor failed during shutdown") from (imu.error or camera.error)
                check_work()
                if stream is not None:
                    sink.tail = True
                    boundaries["tail_drain_enter_ns"] = boottime_ns()
                    stream.finish()
                    boundaries["tail_drain_return_ns"] = boottime_ns()
            monitor.check()
    except (day3.Blocked, FileNotFoundError, ModuleNotFoundError, PermissionError) as error:
        failure, status = day3.error_description(error), "BLOCKED"
    except KeyboardInterrupt:
        failure, status = "Operator interrupted live experiment", "FAIL"
    except (OSError, ValueError, RuntimeError, TypeError, subprocess.SubprocessError) as error:
        failure, status = day3.error_description(error), "FAIL"
    elapsed = monotonic()-started
    pose_stream = stream.summary() if stream is not None else None
    if pose_stream is not None:
        pose_stream["pose_decisions"] = pose_stream.pop("frame_outcomes")
    result = {
        "label": LABEL, "acceptance": status, "failure": failure, "scenario": scenario, "fresh_bias": bias,
        "diagnostic": diagnostic, "imu_detailed_timing": imu_timing, "lifecycle_boottime_ns": boundaries,
        "gpu": gpu_info, "health": monitor.summary(), "capture_queue_capacity": CAPTURE_QUEUE,
        "capture_queue_peak": camera.peak if camera is not None else 0,
        "imu_queue_peak": imu.peak if imu is not None else 0,
        "imu_queue_capacity": imu.pending.maxsize if imu is not None else None,
        "imu_backend": "native" if native_imu_library is not None else "python",
        "native_imu_fifo": ({"capacity": imu.native_capacity, "peak": imu.native_peak,
                             "overflow": imu.native_overflow} if imu is not None and native_imu_library is not None else None),
        "screening": screening, "matched_optical_workload": matched_optical_workload,
        "pose_stream": pose_stream,
        "gpu_dispatch": gpu_dispatch,
        "gpu_work_queue": ({"capacity": gpu_worker.queue.maxsize, "peak": gpu_worker.peak,
                            "max_queue_wait_ns": gpu_worker.max_queue_wait_ns,
                            "overflow": gpu_worker.overflow is not None} if gpu_worker is not None else None),
        "session_wall_s": elapsed, "mean_cpu_pct_one_core": 100*(cpu_seconds()-cpu_started)/max(elapsed, 1e-9),
        "peak_process_rss_kib": getrusage(RUSAGE_SELF).ru_maxrss,
    }
    if imu_timing:
        settings = Path("/proc/sys/kernel/sched_schedstats")
        try:
            result["kernel_sched_schedstats"] = settings.read_text().strip()
        except OSError:
            result["kernel_sched_schedstats"] = None
        with (target / "imu-dispatch.csv").open("x", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(("sample_id", "read_complete_ns", "consumer_dequeued_ns", "ready_ns"))
            writer.writerows(dispatch_entries)
        result["imu_dispatch_trace"] = {"retained": len(dispatch_entries), "evicted": dispatch_count-len(dispatch_entries)}
    if (target / "camera.csv").is_file() and (target / "decisions.csv").is_file():
        accounting, decisions = reconcile(target, scenario_frames, aborted=failure is not None)
        if camera is not None:
            accounting["complete_accounting"] &= accounting["observed"] == camera.captured
        result.update(accounting=accounting, **measure(target, decisions, accounting, fit, bias, imu, diagnostic_window))
        if imu_timing and result["imu_observation_window_ns"]:
            lower, upper = result["imu_observation_window_ns"]
            delays = [dequeued-done for _, done, dequeued, ready in dispatch_entries if lower <= ready <= upper]
            result["imu_dispatch_trace"]["active"] = {
                "samples": len(delays), "timing": percentiles_ns(delays),
                "max_ms": max(delays)/1e6 if delays else None, "at_least_50_ms": sum(d >= 50_000_000 for d in delays),
            }
        if failure is None:
            result["failed_gates"] = gates(result) if diagnostic is None else diagnostic_gates(result)
            if diagnostic == "camera-imu-gpu":
                result["b04_2_gates_failed"] = gates(result)
            if result["failed_gates"]:
                result["acceptance"] = "FAIL"
    write_json(target / "metrics.json", result)
    return result


def phase_latency(decisions: list[dict], final_camera_callback_ns: int | None) -> dict:
    """Preserve aggregate timing separately. Use only completed GPU frames per phase."""
    result = {}
    for phase in ("stream", "tail"):
        completed = [d for d in decisions if d["status"] == "stabilized" and d["phase"] == phase]
        timing = {}
        for name in DURATION_COLUMNS:
            values = [int(row[name]) for row in completed]
            if values:
                timing[name] = percentiles_ns(values) | {"max_ms": max(values)/1e6}
        result[phase] = {
            "stabilized_frames": len(completed), "timing": timing,
            "gpu_window_ns": [int(completed[0]["gpu_start_ns"]), int(completed[-1]["gpu_done_ns"])] if completed else None,
        }
    tail_window = result["tail"]["gpu_window_ns"]
    result["final_camera_callback_to_first_tail_gpu_start_ns"] = (
        tail_window[0]-final_camera_callback_ns if tail_window is not None and final_camera_callback_ns is not None else None
    )
    return result


def measure(target: Path, decisions: list[dict], accounting: dict, fit: dict, bias: dict | None, imu,
            imu_only_window: tuple[int, int] | None = None) -> dict:
    stabilized = [row for row in decisions if row["status"] == "stabilized"]
    timing = {name: percentiles_ns(int(row[name]) for row in stabilized) for name in DURATION_COLUMNS}
    steady = [int(row["gpu_done_ns"]) for row in stabilized if row["phase"] == "stream"]
    fps = (len(steady)-1)*1e9/(steady[-1]-steady[0]) if len(steady) > 1 and steady[-1] > steady[0] else None
    camera_window = accounting["observation_window_ns"]
    window = imu_only_window or camera_window
    imu_metrics = None
    peak_roll = 0.
    if imu is not None and window is not None:
        imu_metrics = summarize_imu_csv(target / "imu.csv", *window)
        imu_metrics["reconciled"] = (imu_metrics["total_logged_samples"] == imu.captured
                                     and imu_metrics["total_logged_queue_drops"] == imu.dropped
                                     and imu_metrics["logged_id_mismatches"] == 0)
        imu_metrics["clipped_gyro_observations"] = 0
        if bias is not None:
            axis = np.asarray(fit["axis_in_imu"])
            bias_rad_s = np.asarray(bias["gyro_bias_rad_s"])
            for sample in rows(target / "imu.csv"):
                if window[0] <= int(sample["ready_ns"]) <= window[1] and sample["status"] == "queued":
                    imu_metrics["clipped_gyro_observations"] += any(int(sample[f"g{a}_raw"]) in (-32768, 32767) for a in "xyz")
                    rates = np.array([float(sample[f"g{a}_rad_s"]) for a in "xyz"])
                    peak_roll = max(peak_roll, abs(degrees(float((rates-bias_rad_s) @ axis))))
    return {"imu": imu_metrics, "timing": timing, "steady_processing_fps": fps,
            "imu_observation_window_ns": window,
            "timing_by_phase": phase_latency(decisions, camera_window[-1] if camera_window is not None else None),
            "gpu_completed_frames": len(stabilized),
            "max_invalid_fraction": max((float(row["invalid_fraction"]) for row in stabilized), default=None),
            "max_abs_applied_roll_deg": max((abs(float(row["correction_deg"])) for row in stabilized), default=None),
            "peak_abs_projected_gyro_deg_s": peak_roll}


def gates(result: dict) -> list[str]:
    accounting, scenario = result["accounting"], result["scenario"]
    outcomes, camera, imu = accounting["outcomes"], accounting["camera"], result["imu"]
    failed = []
    if result.get("imu_dispatch_trace", {}).get("evicted", 0):
        failed.append("bounded IMU dispatch trace overflowed")
    if not accounting["complete_accounting"] or accounting["observed"] != accounting["expected"]:
        failed.append("incomplete camera accounting or requested count")
    if (accounting["sequence_missing"] or accounting["sequence_reversed"] or accounting["missing_sequence_metadata"]
            or (camera["fps_or_hz"] or 0) < 29.7 or camera["gaps_over_limit"] or camera["non_monotonic"]):
        failed.append("camera cadence or sequence")
    if (not imu or not imu["reconciled"] or imu["active_queue_drops"] or imu["non_monotonic"]
            or imu["clipped_gyro_observations"] or not 190 <= (imu["fps_or_hz"] or 0) <= 210):
        failed.append("IMU accounting, gyro clipping or mean observation rate")
    if scenario == "preflight":
        if outcomes["bypassed"] != accounting["expected"] or result["gpu_completed_frames"]:
            failed.append("preflight probe did not complete without GPU frame work")
        return failed
    if (outcomes["invalid"] or outcomes["dropped"] or outcomes["bypassed"]
            or result["gpu_completed_frames"] != accounting["expected"]):
        failed.append("unstabilized camera outcomes")
    if (result["steady_processing_fps"] or 0) < 29.7:
        failed.append("actual steady GPU completion cadence below 29.7 FPS")
    if result["max_invalid_fraction"] is None or result["max_invalid_fraction"] > .05:
        failed.append("invalid area above 5% or no processed frames")
    if scenario == "stationary" and (result["max_abs_applied_roll_deg"] or 0) > 1:
        failed.append("stationary correction exceeded 1 degree")
    if scenario == "roll" and (
        result["peak_abs_projected_gyro_deg_s"] < 4 or (result["max_abs_applied_roll_deg"] or 0) < .1
    ):
        failed.append("controlled roll lacked gyro excitation or applied image correction")
    if (scenario == "sustain" or result.get("matched_optical_workload")) and (not imu or not imu["continuous_observation"]):
        failed.append("active IMU continuity failed at the 10 ms boundary")
    return failed


def diagnostic_gates(result: dict) -> list[str]:
    accounting, imu = result["accounting"], result["imu"]
    failed = []
    if (not imu or not imu["reconciled"] or imu["active_queue_drops"] or imu["non_monotonic"]
            or not imu["fps_or_hz"]):
        failed.append("missing or inconsistent diagnostic IMU data")
    if not accounting["complete_accounting"] or accounting["observed"] != accounting["expected"]:
        failed.append("incomplete diagnostic camera accounting")
    camera = accounting["camera"]
    if accounting["expected"] and (accounting["outcomes"]["dropped"] or accounting["sequence_missing"]
                                    or (camera["fps_or_hz"] or 0) < 29.7 or camera["gaps_over_limit"]):
        failed.append("diagnostic camera cadence or frame loss")
    if result["diagnostic"] == "camera-imu-gpu" and not result["gpu_completed_frames"]:
        failed.append("diagnostic GPU arm executed no warp")
    if result.get("imu_dispatch_trace", {}).get("evicted", 0):
        failed.append("bounded IMU dispatch trace overflowed")
    return failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=SCENARIOS)
    parser.add_argument("workset", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--prior", type=Path, help="sealed PASS output of the preceding B04 scenario")
    parser.add_argument("--diagnostic", choices=DIAGNOSTIC_MODES, help="run an 8-second stationary comparison arm")
    parser.add_argument("--imu-timing", action="store_true", help="record bounded detailed IMU timing for the stationary run")
    parser.add_argument("--gpu-dispatch", choices=("inline", "worker"), default="inline")
    parser.add_argument("--imu-backend", choices=("python", "native"), default="python")
    parser.add_argument("--imu-library", type=Path, help="path to libevs_imu.so")
    parser.add_argument("--screening", action="store_true", help="separate stationary 60-second check after B04.2")
    for name in ("calibration", "fit", "evaluation", "reference"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    if args.screening and args.scenario != "sustain":
        parser.error("--screening requires sustain")
    if args.diagnostic and args.scenario != "stationary":
        parser.error("The matched diagnostic uses the 8-second stationary workload")
    if args.imu_timing and args.scenario != "stationary" and not args.screening:
        parser.error("IMU tracing requires stationary or a stationary screening check")
    native = args.imu_backend == "native"
    if native and args.imu_library is None:
        parser.error("The native backend requires --imu-library")
    if native and (args.scenario == "roll" or (args.scenario == "sustain" and not args.screening)):
        parser.error("Native timing/offset validity awaits review. Use stationary diagnostics and screening.")
    try:
        model = day3.require_pi()
        if not args.library.is_file():
            raise day3.Blocked("Build the required V3D native library first")
        if args.output.resolve().is_relative_to(args.workset.resolve()) or (
            args.prior is not None and args.output.resolve().is_relative_to(args.prior.resolve())
        ):
            raise ValueError("Choose an output path outside sealed evidence")
        names = {key: getattr(args, key) for key in ("calibration", "fit", "evaluation", "reference")}
        evidence = day3b.load_evidence(args.workset, names)
        if evidence.manifests["fit"] != FIT_MANIFEST or evidence.fit["offset_ns"] != -1_000_000:
            raise day3.Blocked("Use the accepted Prototype V1 Phase 3A fit")
        frames, predecessor, phases = SCENARIOS[args.scenario]
        if args.screening:
            predecessor = "native-stationary" if native else "stationary"
        elif args.scenario == "roll":
            predecessor = "screening"
        library_hash = day3.digest(args.library)
        imu_library_hash = day3.digest(args.imu_library) if args.imu_library is not None else None
        previous_hash = None
        if predecessor:
            if args.prior is None:
                raise day3.Blocked(f"Provide the sealed PASS output of {predecessor} using --prior")
            previous_hash = day3.checked_evidence(args.prior, f"live-{predecessor}", current_revision=True)
            prior = read_json(args.prior / "experiment.json")["inputs"]
            if prior["fit_manifest_sha256"] != FIT_MANIFEST or prior["library_sha256"] != library_hash:
                raise day3.Blocked("The preceding experiment used a different fit or native build")
            if (args.screening or args.scenario == "roll") and (
                prior.get("gpu_dispatch", "inline") != args.gpu_dispatch
                or prior.get("imu_backend", "python") != args.imu_backend
            ):
                raise day3.Blocked("Use the preceding PASS for the selected IMU backend and GPU dispatch")
            if native and prior.get("imu_library_sha256") != imu_library_hash:
                raise day3.Blocked("The preceding experiment must identify the selected native IMU build")
        if args.screening:
            command = "live-screening"
        elif args.diagnostic:
            command = f"live-diag-{args.diagnostic}"
        elif native and args.scenario == "stationary":
            command = "live-native-stationary"
        else:
            command = f"live-{args.scenario}"
        readiness = f"IMU timing diagnostic {args.diagnostic}" if args.diagnostic else f"{LABEL}, {args.scenario}"
        day3.require_ready(readiness, f"About 2 seconds of startup bias plus {frames/roll.FPS:g} seconds of sampling.", phases)
        status = day3.run_experiment(
            args.output, command,
            lambda target: execute(target, args.scenario, evidence.fit, args.library, diagnostic=args.diagnostic,
                                   imu_timing=args.imu_timing, gpu_dispatch=args.gpu_dispatch,
                                   native_imu_library=args.imu_library if native else None, screening=args.screening),
            inputs={"device_model": model, "label": LABEL, "fit_manifest_sha256": FIT_MANIFEST,
                    "input_manifests": evidence.manifests, "library_sha256": library_hash,
                    "prior_manifest_sha256": previous_hash, "camera_signature": evidence.fit["camera_signature"],
                    "axis_in_imu": evidence.fit["axis_in_imu"], "offset_ns": evidence.fit["offset_ns"],
                    "lookahead": roll.LOOKAHEAD_FRAMES, "strength": roll.SMOOTHING_STRENGTH, "zoom": roll.CROP_ZOOM,
                    "clock": "CLOCK_BOOTTIME", "fan_off_operator_confirmed": True,
                    "diagnostic": args.diagnostic, "imu_detailed_timing": args.imu_timing,
                    "gpu_dispatch": args.gpu_dispatch, "imu_backend": args.imu_backend,
                    "imu_library_sha256": imu_library_hash, "screening": args.screening},
        )
    except (day3.Blocked, FileNotFoundError, PermissionError) as error:
        print(f"BLOCKED {error}", flush=True)
        return 2
    except (ValueError, RuntimeError, KeyError, OSError, KeyboardInterrupt) as error:
        print(f"FAIL {day3.error_description(error)}", flush=True)
        return 1
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[status]


if __name__ == "__main__":
    raise SystemExit(main())
