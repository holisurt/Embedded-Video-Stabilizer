"""Shared stationary startup and an isolated-process diagnostic acquisition option."""

from contextlib import contextmanager
import csv
import gc
from multiprocessing import get_context
from pathlib import Path
from queue import Full, Queue
import signal
from sys import exc_info
from threading import Thread
from time import monotonic

from embedded_video_stabilizer.imu import IMU_GAP_NS
from embedded_video_stabilizer.imu.mpu6050 import TIMING_FIELDS, Mpu6050Source, _now_ns, stationary_bias

BATCH_ROWS = 16
BATCH_CAPACITY = 64


@contextmanager
def gc_trace(path: Path, enabled: bool):
    """Time cyclic collections. Refcount work and GIL ownership are unobserved."""
    if not enabled:
        yield
        return
    with path.open("x", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("start_ns", "end_ns", "generation", "collected"))
        start = 0

        def event(phase, info):
            nonlocal start
            if phase == "start":
                start = _now_ns()
            elif start:
                end = _now_ns()
                if end-start >= 500_000:
                    writer.writerow((start, end, info["generation"], info["collected"]))
                start = 0

        gc.callbacks.append(event)
        try:
            yield
        finally:
            gc.callbacks.remove(event)


@contextmanager
def observation_writer(writer, batch: bool):
    if not batch:
        yield writer.writerow
        return
    jobs = Queue(maxsize=BATCH_CAPACITY)
    pending = []
    failure = None

    def consume():
        nonlocal failure
        try:
            while (job := jobs.get()) is not None:
                writer.writerows(job)
        except Exception as error:
            failure = error

    task = Thread(target=consume, name="imu-csv", daemon=True)
    task.start()

    def record(row):
        if failure is not None:
            raise RuntimeError("IMU CSV writer failed") from failure
        pending.append(row)
        if len(pending) == BATCH_ROWS:
            try:
                jobs.put_nowait(tuple(pending))
            except Full as error:
                raise RuntimeError("IMU CSV backlog reached its fixed capacity") from error
            pending.clear()

    try:
        yield record
    finally:
        if failure is None:
            try:
                if pending:
                    jobs.put(tuple(pending), timeout=1)
                jobs.put(None, timeout=1)
            except Full as error:
                raise TimeoutError("IMU CSV writer could not accept final rows") from error
        task.join(2)
        if task.is_alive():
            raise TimeoutError("IMU CSV writer failed to finish")
        if failure is not None:
            raise RuntimeError("IMU CSV writer failed") from failure


@contextmanager
def logged_imu(target: Path, settings: dict, timing: bool, batch: bool = False):
    with (target / "imu.csv").open("x", newline="") as stream:
        writer = csv.writer(stream)
        columns = ("sample_id", "ready_ns", "read_start_ns", "read_complete_ns", "ax_raw", "ay_raw",
                   "az_raw", "temperature_raw", "gx_raw", "gy_raw", "gz_raw",
                   "gx_rad_s", "gy_rad_s", "gz_rad_s", "status")
        writer.writerow(columns + (TIMING_FIELDS if timing else ()))

        if settings["driver"] != "mpu6050":
            raise ValueError("Live acquisition requires the selected MPU6050")
        with observation_writer(writer, batch) as emit:
            def record(observation, status, details=()):
                emit((observation.sample_id, observation.ready_observed_ns, observation.read_start_ns,
                      observation.read_complete_ns, *observation.raw_counts, *observation.omega_rad_s,
                      status, *details))

            with Mpu6050Source(bus=int(settings["device"].rsplit("-", 1)[-1]),
                               address=int(settings["i2c_address"], 0), observe=record,
                               timing=record if timing else None) as source:
                yield source


def startup_bias(imu, stop, label: str) -> dict | None:
    warmup = monotonic() + 1
    while monotonic() < warmup and not stop.is_set():
        imu.get()
    window = []
    while len(window) < 200 and not stop.is_set():
        window.append(imu.get())
    if stop.is_set():
        return None
    if any(right.sample_id != left.sample_id+1 or not 0 < right.ready_observed_ns-left.ready_observed_ns < IMU_GAP_NS
           for left, right in zip(window, window[1:])):
        raise RuntimeError("Loss or unsupported timestamp interval in stationary bias window")
    bias = stationary_bias(window, provenance=f"stationary startup window for {label}")
    return {"gyro_bias_rad_s": bias.omega_rad_s, "provenance": bias.provenance,
            "first_sample_id": window[0].sample_id, "last_sample_id": window[-1].sample_id}


def _capture_process(target, settings, timing, batch, stop, channel):
    # The parent coordinates SIGINT and bounded shutdown.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        with gc_trace(target / "timing_imu_gc.csv", timing), logged_imu(target, settings, timing, batch) as source:
            channel.send(("bias", startup_bias(source, stop, target.name)))
            while not stop.is_set():
                source.get()
        if source.error is not None:
            raise RuntimeError("IMU acquisition failed") from source.error
        channel.send(("counts", (source.captured, source.dropped, source.peak)))
    except Exception as error:
        channel.send(("error", f"{error}: {error.__cause__}" if error.__cause__ else str(error)))
    finally:
        channel.close()


class ProcessImu:
    """Pre-rig recorder. Only status crosses the pipe; measurement rows stay in the child."""

    def __init__(self, target: Path, settings: dict, timing: bool, batch: bool = False):
        context = get_context("spawn")
        self.channel, self.sender = context.Pipe(duplex=False)
        self.stop = context.Event()
        self.child = context.Process(target=_capture_process,
                                     args=(target, settings, timing, batch, self.stop, self.sender),
                                     name="evs-imu-recorder")
        self.bias = None
        self.captured = self.dropped = self.peak = 0

    def _receive(self):
        try:
            kind, payload = self.channel.recv()
        except EOFError as error:
            raise RuntimeError(f"IMU recorder stopped unexpectedly ({self.child.exitcode})") from error
        if kind == "error":
            raise RuntimeError(f"IMU recorder failed: {payload}")
        if kind == "bias":
            self.bias = payload
        if kind == "counts":
            self.captured, self.dropped, self.peak = payload
        return kind

    def __enter__(self):
        try:
            self.child.start()
            self.sender.close()
            if not self.channel.poll(8) or self._receive() != "bias":
                raise TimeoutError("IMU recorder startup acknowledgement timed out")
            return self
        except BaseException:
            self.__exit__(*exc_info())
            raise

    def check(self):
        if self.channel.poll() or not self.child.is_alive():
            self._receive()

    def __exit__(self, error_type, *_exc):
        try:
            if self.child.pid is not None:
                self.stop.set()
                self.child.join(4)
                if self.child.is_alive():
                    self.child.terminate()
                    self.child.join(2)
                    if self.child.is_alive():
                        self.child.kill()
                        self.child.join(2)
                    if error_type is None:
                        raise TimeoutError("IMU recorder failed to stop")
                elif error_type is None and (self.child.exitcode != 0 or self._receive() != "counts"):
                    raise RuntimeError("IMU recorder exited without final accounting")
        finally:
            self.channel.close()
            self.sender.close()
            self.child.close()
