"""MPU6050 polling acquisition with CLOCK_BOOTTIME observations."""

from contextlib import ExitStack
from dataclasses import dataclass
from math import pi
from os import pread
from queue import Empty, Full, Queue
from struct import Struct
from threading import Event, Thread
from time import CLOCK_BOOTTIME, clock_gettime_ns, thread_time_ns
from typing import Callable

import numpy as np

from embedded_video_stabilizer.imu import GyroBias, GyroSample, estimate_stationary_bias

REGISTERS = {0x6B: 0x01, 0x6C: 0x00, 0x19: 4, 0x1A: 3, 0x1B: 8, 0x1C: 0, 0x37: 0, 0x38: 1}
BURST = Struct(">7h")
GYRO_RAD_S_PER_LSB = pi / (180 * 65.5)
POLL_WAIT_NS = 500_000
TIMING_FIELDS = ("poll_count", "poll_wall_ns", "max_poll_wall_ns", "wake_excess_ns",
                 "previous_csv_wall_ns", "thread_cpu_ns", "scheduler_wait_ns", "publication_ns",
                 "publish_complete_ns", "first_poll_start_ns")
DETAILED_TIMING_FIELDS = ("wait_count", "wait_requested_ns", "wait_wall_ns", "schedstat_read_wall_ns")


def _now_ns() -> int:
    return clock_gettime_ns(CLOCK_BOOTTIME)


@dataclass(frozen=True)
class ImuObservation:
    sample_id: int
    ready_observed_ns: int
    read_start_ns: int
    read_complete_ns: int
    raw_counts: tuple[int, int, int, int, int, int, int]

    @property
    def omega_rad_s(self) -> tuple[float, float, float]:
        return tuple(value * GYRO_RAD_S_PER_LSB for value in self.raw_counts[4:])


def stationary_bias(observations: list[ImuObservation], *, provenance: str) -> GyroBias:
    """Estimate bias with known-stationary assumption and conservative motion checks."""
    if len(observations) < 180:
        raise ValueError("Bias estimation requires at least 180 observations")
    accel_g = np.array([obs.raw_counts[:3] for obs in observations]) / 16384
    magnitudes = np.linalg.norm(accel_g, axis=1)
    rate_mean = np.array([obs.omega_rad_s for obs in observations]).mean(axis=0)
    if not 0.65 <= magnitudes.mean() <= 1.35 or magnitudes.std() > 0.08 or np.linalg.norm(rate_mean) > 0.35:
        raise ValueError("Startup data fail stationarity bounds")
    samples = [GyroSample(obs.sample_id, obs.ready_observed_ns, obs.omega_rad_s) for obs in observations]
    return estimate_stationary_bias(samples, provenance=provenance, min_samples=180, max_std_rad_s=0.015)


class Mpu6050Source:
    def __init__(
        self, *, bus: int = 1, address: int = 0x68, capacity: int = 1024,
        observe: Callable[[ImuObservation, str], None],
        timing: Callable[[ImuObservation, str, tuple], None] | None = None,
        detailed_timing: bool = False,
    ) -> None:
        if capacity < 1:
            raise ValueError("IMU queue capacity must be positive")
        self.bus_number = bus
        self.address = address
        self.pending: Queue[ImuObservation] = Queue(maxsize=capacity)
        self.observe = observe
        self.timing = timing
        self.detailed_timing = detailed_timing
        self.stop = Event()
        self.captured = 0
        self.dropped = 0
        self.peak = 0
        self.error: Exception | None = None
        self._thread: Thread | None = None

    def __enter__(self) -> "Mpu6050Source":
        from smbus2 import SMBus

        # The worker owns the I2C descriptor from open to close.
        started = Event()

        def collect() -> None:
            try:
                with ExitStack() as stack:
                    bus = stack.enter_context(SMBus(self.bus_number))
                    device = self.address
                    if bus.read_byte_data(device, 0x75) != 0x68:
                        raise RuntimeError("MPU6050 WHO_AM_I differs from 0x68")
                    for reg, value in REGISTERS.items():
                        bus.write_byte_data(device, reg, value)
                        if bus.read_byte_data(device, reg) != value:
                            raise RuntimeError(f"MPU6050 register 0x{reg:02x} did not latch")
                    bus.read_byte_data(device, 0x3A)
                    started.set()
                    last_ready = _now_ns()
                    timing = self.timing
                    sched = None
                    if timing:
                        try:
                            sched = stack.enter_context(open("/proc/thread-self/schedstat", "rb"))
                        except OSError:
                            pass
                    def sched_wait():
                        if sched is not None:
                            try:
                                return int(pread(sched.fileno(), 256, 0).split()[1])
                            except (OSError, IndexError, ValueError):
                                return None
                        return None

                    counts = poll_total = poll_peak = wake_peak = csv_ns = first_poll = 0
                    wait_count = wait_wall = 0
                    last_cpu = thread_time_ns() if timing else 0
                    last_sched = sched_wait() if timing else None
                    while not self.stop.is_set():
                        poll_start = _now_ns() if timing else 0
                        data_ready = bus.read_byte_data(device, 0x3A) & 1
                        observed = _now_ns()
                        if timing:
                            if not counts:
                                first_poll = poll_start
                            elapsed = observed - poll_start
                            counts += 1
                            poll_total += elapsed
                            poll_peak = max(poll_peak, elapsed)
                        if not data_ready:
                            if observed - last_ready > 500_000_000:
                                raise TimeoutError("MPU6050 data-ready timed out")
                            sleep_start = _now_ns() if timing else 0
                            self.stop.wait(POLL_WAIT_NS / 1e9)
                            if timing:
                                elapsed = _now_ns() - sleep_start
                                wake_peak = max(wake_peak, elapsed - POLL_WAIT_NS)
                                if self.detailed_timing:
                                    wait_count += 1
                                    wait_wall += elapsed
                            continue
                        ready = observed
                        last_ready = ready
                        read_start = _now_ns()
                        raw = bus.read_i2c_block_data(device, 0x3B, BURST.size)
                        read_end = _now_ns()
                        sample = ImuObservation(self.captured, ready, read_start, read_end,
                                                BURST.unpack(bytes(raw)))
                        self.captured += 1
                        status = "queued"
                        publish_start = _now_ns() if timing else 0
                        try:
                            self.pending.put_nowait(sample)
                            self.peak = max(self.peak, self.pending.qsize())
                        except Full:
                            self.dropped += 1
                            status = "drop_newest"
                        if timing:
                            published = _now_ns()
                            cpu = thread_time_ns()
                            sched_start = _now_ns() if self.detailed_timing else 0
                            wait = sched_wait()
                            sched_wall = _now_ns()-sched_start if self.detailed_timing and sched is not None else None
                            sched_delta = wait - last_sched if wait is not None and last_sched is not None else None
                            start_log = _now_ns()
                            details = (counts, poll_total, poll_peak, wake_peak, csv_ns, cpu-last_cpu, sched_delta,
                                       published-publish_start, published, first_poll)
                            if self.detailed_timing:
                                details += (wait_count, wait_count*POLL_WAIT_NS, wait_wall, sched_wall)
                            timing(sample, status, details)
                            csv_ns = _now_ns() - start_log
                            counts = poll_total = poll_peak = wake_peak = 0
                            wait_count = wait_wall = 0
                            last_cpu, last_sched = cpu, wait
                        else:
                            self.observe(sample, status)
            except Exception as error:
                self.error = error
            finally:
                started.set()

        self._thread = Thread(target=collect, name="mpu6050")
        self._thread.start()
        if not started.wait(3) or self.error is not None:
            self.__exit__(None)
            raise RuntimeError("MPU6050 startup failed") from self.error
        return self

    def get(self, *, timeout_s: float = 1) -> ImuObservation:
        if self.error is not None:
            raise RuntimeError("IMU capture failed") from self.error
        try:
            return self.pending.get(timeout=timeout_s)
        except Empty as error:
            raise RuntimeError("IMU sample timeout") from (self.error or error)

    def drain_pending(self) -> None:
        while True:
            try:
                self.pending.get_nowait()
            except Empty:
                break

    def __exit__(self, *_exc) -> None:
        self.stop.set()
        if self._thread is not None:
            self._thread.join(timeout=4)
            if self._thread.is_alive():
                raise TimeoutError("IMU worker failed to stop")
