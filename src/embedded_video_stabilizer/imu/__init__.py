"""Offline gyroscope records and stationary bias estimation."""

from dataclasses import dataclass
from typing import Iterable

import numpy as np

from embedded_video_stabilizer.sync import ClockDomain, DataStatus, integer, ordered_ns

IMU_GAP_NS = 10_000_000


@dataclass(frozen=True)
class GyroSample:
    sample_id: int
    timestamp_ns: int
    omega_rad_s: tuple[float, float, float]
    status: DataStatus = DataStatus.OK


@dataclass(frozen=True)
class GyroSeries:
    clock: ClockDomain
    samples: tuple[GyroSample, ...]
    max_gap_ns: int

    def __post_init__(self) -> None:
        if not isinstance(self.clock, ClockDomain):
            raise ValueError("Gyro series requires clock metadata")
        if len(self.samples) < 2:
            raise ValueError("At least two gyro samples are required")
        if any(
            integer(s.sample_id, "Sample ID") != i or s.status is not DataStatus.OK
            for i, s in enumerate(self.samples)
        ):
            raise ValueError("Sample IDs must be contiguous from zero with OK status")
        ordered_ns(self.timestamps_ns, max_gap_ns=self.max_gap_ns)
        rates = np.asarray([s.omega_rad_s for s in self.samples], dtype=float)
        if rates.shape != (len(self.samples), 3) or not np.isfinite(rates).all():
            raise ValueError("Each gyro sample needs three finite rates (rad/s)")

    @property
    def timestamps_ns(self) -> tuple[int, ...]:
        return tuple(s.timestamp_ns for s in self.samples)


@dataclass(frozen=True)
class GyroBias:
    omega_rad_s: tuple[float, float, float]
    provenance: str

    def __post_init__(self) -> None:
        rates = np.asarray(self.omega_rad_s, dtype=float)
        if rates.shape != (3,) or not np.isfinite(rates).all():
            raise ValueError("Gyro bias requires three finite rates (rad/s)")
        if not isinstance(self.provenance, str) or not self.provenance.strip():
            raise ValueError("Gyro bias requires provenance")


def estimate_stationary_bias(
    samples: Iterable[GyroSample], *, provenance: str, max_std_rad_s: float, min_samples: int = 2
) -> GyroBias:
    """Average a known stationary segment with an explicit per-axis noise ceiling.

    This diagnostic cannot distinguish constant rotation from a constant bias.
    """
    samples = tuple(samples)
    if min_samples < 2 or len(samples) < min_samples or any(
        sample.status is not DataStatus.OK for sample in samples
    ):
        raise ValueError("Insufficient valid stationary samples")
    rates = np.asarray([s.omega_rad_s for s in samples], dtype=float)
    if rates.shape != (len(samples), 3) or not np.isfinite(rates).all():
        raise ValueError("Stationary samples require finite three-axis rates")
    if not np.isfinite(max_std_rad_s) or max_std_rad_s <= 0:
        raise ValueError("Stationary threshold must be finite and positive")
    if np.any(rates.std(axis=0) > max_std_rad_s):
        raise ValueError("Stationary segment exceeds the gyro noise threshold")
    return GyroBias(tuple(rates.mean(axis=0).tolist()), provenance)
