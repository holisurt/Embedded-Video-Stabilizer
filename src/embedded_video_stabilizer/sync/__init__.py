"""Validated clock alignment and interpolation for recorded streams."""

from bisect import bisect_right
from dataclasses import dataclass
from enum import StrEnum
from numbers import Integral
from typing import Iterable, Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray


class TimestampQuality(StrEnum):
    SYNTHETIC = "synthetic"
    SENSOR = "sensor"
    HOST_POLL = "host_poll"


class DataStatus(StrEnum):
    OK = "ok"
    GAP = "gap"
    INVALID = "invalid"


def integer(value: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ValueError(f"{label} must be an integer")
    return int(value)


def ordered_ns(values: Iterable[int], *, max_gap_ns: int) -> tuple[int, ...]:
    """Validate in input order and subtract Python integers before any float conversion."""
    max_gap_ns = integer(max_gap_ns, "Maximum gap")
    times = tuple(integer(t, "Timestamp (ns)") for t in values)
    if not times or max_gap_ns <= 0:
        raise ValueError("Timestamps and a positive gap limit are required")
    for left, right in zip(times, times[1:]):
        if right <= left:
            raise ValueError("Timestamps must be strictly increasing")
        if right - left > max_gap_ns:
            raise ValueError("Timestamp gap exceeds the configured limit")
    return times


@dataclass(frozen=True)
class ClockDomain:
    name: str
    scale: Literal["synthetic", "boottime", "monotonic"]
    epoch: str
    reference_ns: int
    event: str
    quality: TimestampQuality

    def __post_init__(self) -> None:
        for field in (self.name, self.epoch, self.event):
            if not isinstance(field, str) or not field.strip():
                raise ValueError("Clock name, epoch and timestamp event are required")
        integer(self.reference_ns, "Clock reference (ns)")
        if self.scale not in ("synthetic", "boottime", "monotonic"):
            raise ValueError("Unsupported clock scale")
        if not isinstance(self.quality, TimestampQuality):
            raise ValueError("Timestamp quality is required")
        if (self.scale == "synthetic") != (self.quality == TimestampQuality.SYNTHETIC):
            raise ValueError("Synthetic timestamp quality must match the clock scale")


@dataclass(frozen=True)
class ClockAlignment:
    imu: ClockDomain
    camera: ClockDomain
    imu_to_camera_offset_ns: int

    def __post_init__(self) -> None:
        integer(self.imu_to_camera_offset_ns, "Clock offset (ns)")
        if (self.imu.scale, self.imu.epoch) != (self.camera.scale, self.camera.epoch):
            raise ValueError("Clock domains must have a comparable scale and epoch")

    def to_camera(self, imu_ns: int) -> int:
        return integer(imu_ns, "IMU timestamp (ns)") + int(self.imu_to_camera_offset_ns)


@dataclass(frozen=True)
class FrameTimestamp:
    frame_id: int
    sensor_timestamp_ns: int
    exposure_us: float
    status: DataStatus = DataStatus.OK


def frame_times(records: Iterable[FrameTimestamp], *, max_gap_ns: int) -> tuple[int, ...]:
    records = tuple(records)
    for expected, frame in enumerate(records):
        if integer(frame.frame_id, "Frame ID") != expected or frame.status is not DataStatus.OK:
            raise ValueError("Frame IDs must be contiguous from zero with OK status")
        if not np.isfinite(frame.exposure_us) or frame.exposure_us < 0:
            raise ValueError("Exposure must be finite and nonnegative (us)")
    return ordered_ns((frame.sensor_timestamp_ns for frame in records), max_gap_ns=max_gap_ns)


def bracket(times: tuple[int, ...], timestamp_ns: int) -> tuple[int, int, float]:
    """Bracket an integer query in an already validated sequence."""
    query = integer(timestamp_ns, "Query timestamp (ns)")
    if not times or query < times[0] or query > times[-1]:
        raise ValueError("Insufficient timestamp coverage: extrapolation is disabled")
    left = bisect_right(times, query) - 1
    if times[left] == query:
        return left, left, 0.0
    right = left + 1
    return left, right, (query - times[left]) / (times[right] - times[left])


def interpolate(
    times: Iterable[int], values: ArrayLike, queries: Iterable[int], *, max_gap_ns: int
) -> NDArray[np.float64]:
    """Linearly interpolate a scalar or vector signal without bridging invalid gaps."""
    times = ordered_ns(times, max_gap_ns=max_gap_ns)
    data = np.asarray(values, dtype=np.float64)
    if data.ndim not in (1, 2) or len(data) != len(times) or not np.isfinite(data).all():
        raise ValueError("Expected one finite scalar or vector per timestamp")
    output = []
    for query in queries:
        left, right, fraction = bracket(times, query)
        output.append((1 - fraction) * data[left] + fraction * data[right])
    return np.asarray(output).reshape((len(output), *data.shape[1:]))


def estimate_offset_ns(
    imu_times_ns: Iterable[int],
    imu_signal: ArrayLike,
    camera_times_ns: Iterable[int],
    camera_signal: ArrayLike,
    candidates_ns: Iterable[int],
    *,
    imu_max_gap_ns: int,
    camera_max_gap_ns: int,
    min_overlap: int = 20,
    min_std: float = 1e-4,
    min_correlation: float = 0.95,
    min_peak_margin: float = 0.02,
) -> int:
    """Grid-search a signed offset from matched scalar motion signatures.

    All candidates use the same interior camera samples. Reject flat signals,
    weak matches and competing correlation peaks. Thresholds are signal-specific.
    """
    it = ordered_ns(imu_times_ns, max_gap_ns=imu_max_gap_ns)
    ct = ordered_ns(camera_times_ns, max_gap_ns=camera_max_gap_ns)
    candidates = ordered_ns(candidates_ns, max_gap_ns=2**63 - 1)
    if len(candidates) < 3 or min_overlap < 3:
        raise ValueError("Offset estimation requires at least three candidates and samples")
    if (not np.isfinite([min_std, min_correlation, min_peak_margin]).all()
            or min_std <= 0 or not 0 < min_correlation <= 1 or min_peak_margin <= 0):
        raise ValueError("Offset estimation thresholds must be finite and positive")
    x, y = (np.asarray(signal, dtype=float) for signal in (imu_signal, camera_signal))
    if x.shape != (len(it),) or y.shape != (len(ct),):
        raise ValueError("Offset estimation requires matched scalar signals")
    if not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError("Offset estimation requires finite signals")
    indices = [i for i, t in enumerate(ct) if it[0] + candidates[-1] <= t <= it[-1] + candidates[0]]
    if len(indices) < min_overlap:
        raise ValueError("Insufficient common overlap for offset search")
    target = y[indices] - y[indices].mean()
    if target.std() < min_std:
        raise ValueError("Low-motion camera signal")
    scores = []
    for offset in candidates:
        aligned = interpolate(
            it, x, (ct[i] - offset for i in indices), max_gap_ns=imu_max_gap_ns
        )
        aligned -= aligned.mean()
        score = -1.0
        if aligned.std() >= min_std:
            score = float(aligned @ target / (np.linalg.norm(aligned) * np.linalg.norm(target)))
        scores.append(score)
    best = int(np.argmax(scores))
    if scores[best] < min_correlation:
        raise ValueError("Low-motion or unmatched signals")
    peaks = [
        score for i, score in enumerate(scores)
        if i != best
        and (i == 0 or score >= scores[i - 1])
        and (i == len(scores) - 1 or score >= scores[i + 1])
    ]
    if peaks and scores[best] - max(peaks) < min_peak_margin:
        raise ValueError("Ambiguous clock offset")
    if best in (0, len(scores) - 1):
        raise ValueError("Offset optimum is at the search boundary")
    return candidates[best]
