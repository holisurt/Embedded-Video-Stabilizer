"""Hamilton quaternion math and native-rate world-to-camera integration."""

from dataclasses import dataclass
from typing import Iterable

import numpy as np
from numpy.typing import ArrayLike, NDArray

from embedded_video_stabilizer.imu import GyroBias, GyroSeries
from embedded_video_stabilizer.sync import ClockAlignment, ClockDomain, bracket, ordered_ns

Quaternion = NDArray[np.float64]


def _components(q: ArrayLike) -> Quaternion:
    q = np.asarray(q, dtype=float)
    if q.shape != (4,) or not np.isfinite(q).all():
        raise ValueError("Expected a finite scalar-first quaternion")
    return q


def normalize(q: ArrayLike) -> Quaternion:
    q = _components(q)
    scale = np.max(np.abs(q))
    if scale == 0:
        raise ValueError("Zero quaternion")
    scaled = q / scale
    return scaled / np.linalg.norm(scaled)


def multiply(a: ArrayLike, b: ArrayLike) -> Quaternion:
    """Hamilton product of scalar-first quaternions."""
    aw, ax, ay, az = _components(a)
    bw, bx, by, bz = _components(b)
    return np.array([
        aw*bw - ax*bx - ay*by - az*bz,
        aw*bx + ax*bw + ay*bz - az*by,
        aw*by - ax*bz + ay*bw + az*bx,
        aw*bz + ax*by - ay*bx + az*bw,
    ])


def conjugate(q: ArrayLike) -> Quaternion:
    """Conjugate of a quaternion. For a unit quaternion this is its inverse."""
    return _components(q) * [1, -1, -1, -1]


def inverse(q: ArrayLike) -> Quaternion:
    q = _components(q)
    scale = np.max(np.abs(q))
    if scale == 0:
        raise ValueError("Zero quaternion has no inverse")
    scaled = q / scale
    return (conjugate(scaled) / (scaled @ scaled)) / scale


def from_rotation_vector(vector_rad: ArrayLike) -> Quaternion:
    vector = np.asarray(vector_rad, dtype=float)
    if vector.shape != (3,) or not np.isfinite(vector).all():
        raise ValueError("Expected a finite three-axis rotation vector (rad)")
    half_angle = np.linalg.norm(vector) / 2
    return normalize(np.r_[np.cos(half_angle), 0.5 * np.sinc(half_angle / np.pi) * vector])


def to_rotation_matrix(q: ArrayLike) -> NDArray[np.float64]:
    w, x, y, z = normalize(q)
    return np.array([
        [1 - 2*(y*y + z*z), 2*(x*y - z*w), 2*(x*z + y*w)],
        [2*(x*y + z*w), 1 - 2*(x*x + z*z), 2*(y*z - x*w)],
        [2*(x*z - y*w), 2*(y*z + x*w), 1 - 2*(x*x + y*y)],
    ])


def slerp(a: ArrayLike, b: ArrayLike, fraction: float) -> Quaternion:
    if not 0 <= fraction <= 1:
        raise ValueError("SLERP fraction must lie between zero and one")
    a, b = normalize(a), normalize(b)
    dot = float(a @ b)
    if dot < 0:
        b, dot = -b, -dot
    if dot > 0.9995:
        return normalize((1 - fraction) * a + fraction * b)
    angle = np.arccos(dot)
    return normalize((np.sin((1 - fraction) * angle) * a + np.sin(fraction * angle) * b)
                     / np.sin(angle))


def rotation_matrix(value: ArrayLike) -> NDArray[np.float64]:
    matrix = np.asarray(value, dtype=float)
    if matrix.shape != (3, 3) or not np.isfinite(matrix).all():
        raise ValueError("R_ci must be a finite 3 by 3 matrix")
    if (not np.allclose(matrix.T @ matrix, np.eye(3), atol=1e-6, rtol=0)
            or not np.isclose(np.linalg.det(matrix), 1, atol=1e-6, rtol=0)):
        raise ValueError("R_ci must be an orthogonal proper rotation")
    return matrix


@dataclass(frozen=True)
class OrientationTrajectory:
    timestamps_ns: tuple[int, ...]
    quaternions: Quaternion
    clock: ClockDomain
    max_gap_ns: int

    def __post_init__(self) -> None:
        if not isinstance(self.clock, ClockDomain):
            raise ValueError("Orientation trajectory requires clock metadata")
        times = ordered_ns(self.timestamps_ns, max_gap_ns=self.max_gap_ns)
        qs = np.asarray(self.quaternions, dtype=float)
        if qs.shape != (len(times), 4) or not np.isfinite(qs).all():
            raise ValueError("Expected one finite quaternion per timestamp")
        if not np.allclose(np.linalg.norm(qs, axis=1), 1, atol=1e-9, rtol=0):
            raise ValueError("Trajectory quaternions must be unit length")
        if np.any(np.sum(qs[1:] * qs[:-1], axis=1) < 0):
            raise ValueError("Trajectory quaternions must be sign-continuous")
        qs = qs.copy()
        qs.setflags(write=False)
        object.__setattr__(self, "quaternions", qs)
        object.__setattr__(self, "timestamps_ns", times)

    def at(
        self, timestamps_ns: Iterable[int], *, clock: ClockDomain, max_gap_ns: int
    ) -> "OrientationTrajectory":
        if clock != self.clock:
            raise ValueError("Resampling requires timestamps in the trajectory clock domain")
        times = ordered_ns(timestamps_ns, max_gap_ns=max_gap_ns)
        poses = []
        for time_ns in times:
            left, right, fraction = bracket(self.timestamps_ns, time_ns)
            q = slerp(self.quaternions[left], self.quaternions[right], fraction)
            poses.append(-q if poses and poses[-1] @ q < 0 else q)
        return OrientationTrajectory(times, np.array(poses), clock, max_gap_ns)


def integrate_gyro(
    series: GyroSeries,
    alignment: ClockAlignment,
    *,
    R_ci: ArrayLike,
    bias: GyroBias,
    initial_wxyz: ArrayLike = (1, 0, 0, 0),
) -> OrientationTrajectory:
    """Left-multiply the exponential of the negative mean body rate per IMU interval."""
    if series.clock != alignment.imu:
        raise ValueError("IMU clock does not match alignment metadata")
    timestamps = tuple(alignment.to_camera(t) for t in series.timestamps_ns)
    # Row vectors implement the transpose of the column-vector convention.
    rates = (np.array([s.omega_rad_s for s in series.samples]) - bias.omega_rad_s)
    rates = rates @ rotation_matrix(R_ci).T
    q = normalize(initial_wxyz)
    quaternions = [q]
    for i, (left, right) in enumerate(zip(timestamps, timestamps[1:])):
        dt_s = (right - left) * 1e-9
        mean_rate = (rates[i] + rates[i + 1]) / 2
        q = integrate_body_step(q, mean_rate, dt_s)
        quaternions.append(q)
    return OrientationTrajectory(timestamps, np.array(quaternions), alignment.camera, series.max_gap_ns)


def integrate_body_step(q: Quaternion, mean_rate_rad_s: NDArray[np.float64], dt_s: float) -> Quaternion:
    """Advance a world-to-camera quaternion over a supported body-rate interval."""
    updated = normalize(multiply(from_rotation_vector(-mean_rate_rad_s * dt_s), q))
    return -updated if updated @ q < 0 else updated
