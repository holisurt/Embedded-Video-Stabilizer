"""MPU6050 polling acquisition with CLOCK_BOOTTIME observations."""

from dataclasses import dataclass
from math import pi
from queue import Empty, Full, Queue
from struct import Struct
from threading import Event, Thread
from time import CLOCK_BOOTTIME, clock_gettime_ns
from typing import Callable

import numpy as np

from embedded_video_stabilizer.imu import GyroBias, GyroSample, estimate_stationary_bias

REGISTERS = {0x6B: 0x01, 0x6C: 0x00, 0x19: 4, 0x1A: 3, 0x1B: 8, 0x1C: 0, 0x37: 0, 0x38: 1}
BURST = Struct(">7h")
GYRO_RAD_S_PER_LSB = pi / (180 * 65.5)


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
    ) -> None:
        if capacity < 1:
            raise ValueError("IMU queue capacity must be positive")
        self.bus_number = bus
        self.address = address
        self.pending: Queue[ImuObservation] = Queue(maxsize=capacity)
        self.observe = observe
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
                with SMBus(self.bus_number) as bus:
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
                    while not self.stop.is_set():
                        if not bus.read_byte_data(device, 0x3A) & 1:
                            if _now_ns() - last_ready > 500_000_000:
                                raise TimeoutError("MPU6050 data-ready timed out")
                            self.stop.wait(0.0005)
                            continue
                        ready = _now_ns()
                        last_ready = ready
                        read_start = _now_ns()
                        raw = bus.read_i2c_block_data(device, 0x3B, BURST.size)
                        read_end = _now_ns()
                        sample = ImuObservation(self.captured, ready, read_start, read_end,
                                                BURST.unpack(bytes(raw)))
                        self.captured += 1
                        status = "queued"
                        try:
                            self.pending.put_nowait(sample)
                            self.peak = max(self.peak, self.pending.qsize())
                        except Full:
                            self.dropped += 1
                            status = "drop_newest"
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
