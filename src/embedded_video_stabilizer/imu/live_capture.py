"""Stationary startup and bounded, asynchronous IMU CSV recording."""

from contextlib import ExitStack, contextmanager
import csv
import gc
from pathlib import Path
from queue import Full, Queue
from threading import Thread
from time import monotonic

from embedded_video_stabilizer.imu import IMU_GAP_NS
from embedded_video_stabilizer.imu.mpu6050 import (
    DETAILED_TIMING_FIELDS, TIMING_FIELDS, ImuObservation, Mpu6050Source, _now_ns, stationary_bias,
)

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
def observation_writer(writer, batch: bool, *, batch_trace=None):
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
                submitted, observations = job
                if batch_trace is None:
                    writer.writerows(observations)
                else:
                    started = _now_ns()
                    writer.writerows(observations)
                    batch_trace.writerow((observations[0][0], observations[-1][0], submitted, started, _now_ns()))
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
                jobs.put_nowait((_now_ns() if batch_trace is not None else None, tuple(pending)))
            except Full as error:
                raise RuntimeError("IMU CSV backlog reached its fixed capacity") from error
            pending.clear()

    try:
        yield record
    finally:
        if failure is None:
            try:
                if pending:
                    jobs.put((_now_ns() if batch_trace is not None else None, tuple(pending)), timeout=1)
                jobs.put(None, timeout=1)
            except Full as error:
                raise TimeoutError("IMU CSV writer could not accept final rows") from error
        task.join(2)
        if task.is_alive():
            raise TimeoutError("IMU CSV writer failed to finish")
        if failure is not None:
            raise RuntimeError("IMU CSV writer failed") from failure


@contextmanager
def logged_imu(target: Path, settings: dict, timing: bool, batch: bool = False, *, detailed_timing: bool = False,
               native_library: Path | None = None):
    with ExitStack() as stack:
        stream = stack.enter_context((target / "imu.csv").open("x", newline=""))
        batch_trace = None
        if detailed_timing:
            if not timing or not batch:
                raise ValueError("Detailed IMU trace requires timing and batched recording")
            batch_trace = csv.writer(stack.enter_context((target / "imu-writer.csv").open("x", newline="")))
            batch_trace.writerow(("first_sample_id", "last_sample_id", "before_enqueue_ns",
                                  "writer_start_ns", "writerows_done_ns"))
        writer = csv.writer(stream)
        columns = ("sample_id", "ready_ns", "read_start_ns", "read_complete_ns", "ax_raw", "ay_raw",
                   "az_raw", "temperature_raw", "gx_raw", "gy_raw", "gz_raw",
                   "gx_rad_s", "gy_rad_s", "gz_rad_s", "status")
        writer.writerow(columns + (TIMING_FIELDS if timing else ()) + (DETAILED_TIMING_FIELDS if detailed_timing else ()))

        if settings["driver"] != "mpu6050":
            raise ValueError("Live acquisition requires the selected MPU6050")
        with observation_writer(writer, batch, batch_trace=batch_trace) as emit:
            def record(observation, status, details=()):
                emit((observation.sample_id, observation.ready_observed_ns, observation.read_start_ns,
                      observation.read_complete_ns, *observation.raw_counts, *observation.omega_rad_s,
                      status, *details))

            source_settings = dict(bus=int(settings["device"].rsplit("-", 1)[-1]),
                                   address=int(settings["i2c_address"], 0), observe=record,
                                   timing=record if timing else None, detailed_timing=detailed_timing)
            if native_library is None:
                imu = Mpu6050Source(**source_settings)
            else:
                from embedded_video_stabilizer.imu.native_mpu6050 import NativeMpu6050Source

                imu = NativeMpu6050Source(native_library, **source_settings)
            with imu as source:
                yield source


def stationary_window(imu: Mpu6050Source, stop) -> list[ImuObservation] | None:
    """Collect the established 200-observation window after one second of warmup."""
    warmup = monotonic() + 1
    while monotonic() < warmup and not stop.is_set():
        imu.get()
    window = []
    while len(window) < 200 and not stop.is_set():
        window.append(imu.get())
    if stop.is_set():
        return None
    return window


def validate_stationary_window(window: list[ImuObservation], label: str) -> dict:
    if any(right.sample_id != left.sample_id+1 or not 0 < right.ready_observed_ns-left.ready_observed_ns < IMU_GAP_NS
           for left, right in zip(window, window[1:])):
        raise RuntimeError("Loss or unsupported timestamp interval in stationary bias window")
    bias = stationary_bias(window, provenance=f"stationary startup window for {label}")
    return {"gyro_bias_rad_s": bias.omega_rad_s, "provenance": bias.provenance,
            "first_sample_id": window[0].sample_id, "last_sample_id": window[-1].sample_id}


def startup_bias(imu: Mpu6050Source, stop, label: str) -> dict | None:
    window = stationary_window(imu, stop)
    return None if window is None else validate_stationary_window(window, label)
