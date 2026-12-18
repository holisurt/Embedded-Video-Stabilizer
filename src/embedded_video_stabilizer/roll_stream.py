"""Bounded, device-independent streaming for the experimental roll model."""

from bisect import bisect_left
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray

from embedded_video_stabilizer.imu import IMU_GAP_NS
from embedded_video_stabilizer.stab.orientation import Quaternion, integrate_body_step, slerp
from embedded_video_stabilizer.stab.smoothing import OrientationSmoother, SmoothedOrientation
from embedded_video_stabilizer.stab.warp import CenteredRollWarp, WarpRequest

FrameStatus = Literal["stabilized", "bypassed", "invalid", "dropped"]


@dataclass(frozen=True)
class RollFrame:
    frame_id: int
    sensor_ns: int
    observed_ns: int
    pixels: NDArray[np.uint8]
    warp_pixels: NDArray[np.uint8] | None = None
    preparation_ns: int = 0


@dataclass(frozen=True)
class RollDecision:
    frame: RollFrame
    status: FrameStatus
    reason: str
    pose: SmoothedOrientation | None = None
    request: WarpRequest | None = None
    lookahead_sensor_ns: int | None = None
    lookahead_observed_ns: int | None = None


@dataclass(frozen=True)
class _ImuPose:
    camera_ns: int
    segment: int
    quaternion: Quaternion | None


class PoseStream:
    """Accept independent camera/IMU arrivals in source order on a single consumer thread.

    Positive offset adds to the IMU timestamp on the camera clock. Source order is
    required per input, while relative arrival order across the two inputs may vary.
    The sink consumes decisions synchronously and owns any references it retains.
    """

    def __init__(
        self, offset_ns: int, sink: Callable[[RollDecision], None], *,
        request: Callable[[Quaternion, Quaternion], WarpRequest],
        camera_rate: Callable[[NDArray[np.float64]], NDArray[np.float64]],
        lookahead: int, strength: float, frame_capacity: int = 24, imu_capacity: int = 192,
    ) -> None:
        if type(offset_ns) is not int or abs(offset_ns) > 200_000_000 or imu_capacity < 2:
            raise ValueError("Pose stream requires a bounded integer offset and at least two IMU poses")
        self.offset_ns = offset_ns
        self.sink = sink
        self._warp_request = request
        self._camera_rate = camera_rate
        self.frame_capacity = frame_capacity
        self.smoother_settings = dict(lookahead_frames=lookahead, strength=strength, queue_capacity=frame_capacity)
        self.smoother = OrientationSmoother(**self.smoother_settings)
        self.imu_history: deque[_ImuPose] = deque(maxlen=imu_capacity)
        self.waiting: deque[RollFrame] = deque()
        self.associated: deque[RollFrame] = deque()
        self.counts = Counter(dict.fromkeys(("stabilized", "bypassed", "invalid", "dropped"), 0))
        self.reasons: Counter[str] = Counter()
        self.frames_received = self.imu_received = self.source_frame_id_holes = 0
        self.imu_timing_gaps = self.imu_missing_ids = self.imu_invalid = 0
        self.peak_frames = self.peak_imu = self.peak_waiting = self.peak_associated = 0
        self._segment = -1
        self._active_segment: int | None = None
        self._first_imu_id: int | None = None
        self._last_imu_id = -1
        self._last_rate_rad_s = np.zeros(3)
        self._last_frame_id = -1
        self._last_frame_ns = -1
        self.closed = False

    def push_imu(self, sample_id: int, ready_ns: int, omega_rad_s: ArrayLike, *, valid: bool = True) -> None:
        self._require_open()
        mapped_ns = ready_ns + self.offset_ns
        previous = self.imu_history[-1] if self.imu_history else None
        dt_ns = mapped_ns - previous.camera_ns if previous is not None else 0
        if sample_id <= self._last_imu_id or ready_ns < 0 or (previous is not None and dt_ns <= 0):
            raise ValueError("IMU source IDs and readiness timestamps must strictly increase")
        rate = np.asarray(omega_rad_s, dtype=float)
        if rate.shape != (3,) or not np.isfinite(rate).all():
            raise ValueError("Expected three finite gyro rates in rad/s")
        missing = sample_id - self._last_imu_id - 1 if previous is not None else 0
        if self._first_imu_id is None:
            self._first_imu_id = sample_id
        self.imu_missing_ids += missing
        self.imu_timing_gaps += dt_ns >= IMU_GAP_NS
        self.imu_invalid += not valid
        self.imu_received += 1
        current_rate = self._camera_rate(rate)
        quaternion = None
        if valid:
            if previous is None or previous.quaternion is None or dt_ns >= IMU_GAP_NS or missing:
                self._segment += 1
                quaternion = np.array([1., 0., 0., 0.])
            else:
                mean = (current_rate + self._last_rate_rad_s) / 2
                quaternion = integrate_body_step(previous.quaternion, mean, dt_ns * 1e-9)
        self.imu_history.append(_ImuPose(mapped_ns, self._segment, quaternion))
        self.peak_imu = max(self.peak_imu, len(self.imu_history))
        self._last_rate_rad_s = current_rate
        self._last_imu_id = sample_id
        self._associate()

    def push_frame(self, frame: RollFrame) -> None:
        self._require_open()
        if frame.frame_id <= self._last_frame_id or frame.sensor_ns <= self._last_frame_ns:
            raise ValueError("Camera source IDs and sensor timestamps must strictly increase")
        self.source_frame_id_holes += frame.frame_id - self._last_frame_id - 1
        self._last_frame_id = frame.frame_id
        self._last_frame_ns = frame.sensor_ns
        self.frames_received += 1
        if len(self.waiting) + len(self.associated) >= self.frame_capacity:
            self._emit(RollDecision(frame, "dropped", "frame_buffer_full"))
            return
        self.waiting.append(frame)
        self.peak_waiting = max(self.peak_waiting, len(self.waiting))
        self.peak_frames = max(self.peak_frames, len(self.waiting) + len(self.associated))
        self._associate()

    def finish(self) -> None:
        """Drain supported poses with the reference clipped tail; classify unresolved frames."""
        if self.closed:
            return
        self.closed = True
        self._associate(eof=True)
        self._drain_window()

    def summary(self) -> dict:
        return {
            "frames_received": self.frames_received, "frame_outcomes": dict(self.counts),
            "outcome_reasons": dict(self.reasons), "source_frame_id_holes": self.source_frame_id_holes,
            "imu_received": self.imu_received, "imu_intervals_at_or_above_10ms": self.imu_timing_gaps,
            "imu_source_id_range": [self._first_imu_id, self._last_imu_id] if self._first_imu_id is not None else None,
            "imu_missing_source_ids": self.imu_missing_ids, "imu_invalid_observations": self.imu_invalid,
            "imu_segments": self._segment+1, "peak_retained_frames": self.peak_frames,
            "peak_waiting_for_imu_frames": self.peak_waiting, "peak_smoothing_frames": self.peak_associated,
            "peak_retained_imu_poses": self.peak_imu, "frame_capacity": self.frame_capacity,
            "imu_pose_capacity": self.imu_history.maxlen,
        }

    def _require_open(self) -> None:
        if self.closed:
            raise ValueError("Pose stream is closed")

    def _emit(self, decision: RollDecision) -> None:
        self.counts[decision.status] += 1
        if decision.reason:
            self.reasons[decision.reason] += 1
        self.sink(decision)

    def _associate(self, *, eof: bool = False) -> None:
        while self.waiting:
            frame = self.waiting[0]
            pose, segment, reason = self._pose_at(frame.sensor_ns, eof)
            if pose is None and not reason:
                return
            self.waiting.popleft()
            if pose is None:
                self._drain_window()
                self._emit(RollDecision(frame, "invalid", reason))
                continue
            if segment != self._active_segment:
                self._drain_window()
                self.smoother = OrientationSmoother(**self.smoother_settings)
                self._active_segment = segment
            self.associated.append(frame)
            self.peak_associated = max(self.peak_associated, len(self.associated))
            result = self.smoother.push(pose)
            if result is not None:
                self._emit_pose(result)

    def _pose_at(self, camera_ns: int, eof: bool) -> tuple[Quaternion | None, int | None, str]:
        history = self.imu_history
        if not history or camera_ns > history[-1].camera_ns:
            return None, None, "no_future_imu_support" if eof else ""
        if camera_ns < history[0].camera_ns:
            return None, None, "imu_history_expired" if self.imu_received > len(history) else "before_imu_support"
        idx = bisect_left(history, camera_ns, key=lambda pose: pose.camera_ns)
        right = history[idx]
        left = history[idx-1] if idx else None
        if camera_ns == right.camera_ns and right.quaternion is not None:
            next_pose = history[idx+1] if idx+1 < len(history) else None
            if ((left is not None and left.segment == right.segment and left.quaternion is not None)
                    or (next_pose is not None and next_pose.segment == right.segment and next_pose.quaternion is not None)):
                return right.quaternion, right.segment, ""
            if next_pose is None and not eof:
                return None, None, ""
        if (camera_ns != right.camera_ns and left is not None and left.segment == right.segment
                and left.quaternion is not None and right.quaternion is not None):
            fraction = (camera_ns-left.camera_ns)/(right.camera_ns-left.camera_ns)
            return slerp(left.quaternion, right.quaternion, fraction), right.segment, ""
        return None, None, "imu_discontinuity"

    def _emit_pose(self, pose: SmoothedOrientation) -> None:
        last = self.associated[-1]
        frame = self.associated.popleft()
        request = self._warp_request(pose.measured, pose.smoothed)
        self._emit(RollDecision(frame, "stabilized", "", pose, request, last.sensor_ns, last.observed_ns))

    def _drain_window(self) -> None:
        if self._active_segment is not None:
            for pose in self.smoother.drain():
                self._emit_pose(pose)
            self._active_segment = None


class RollStream(PoseStream):
    """Original optical-axis approximation over the shared streaming pipeline."""

    def __init__(
        self, size: tuple[int, int], axis_in_imu: ArrayLike, bias_rad_s: ArrayLike, offset_ns: int,
        sink: Callable[[RollDecision], None], *, lookahead: int = 15, strength: float = 0.85,
        zoom: float = 1.15, frame_capacity: int = 24, imu_capacity: int = 192,
    ) -> None:
        self.axis = np.array(axis_in_imu, dtype=float, copy=True)
        bias = np.asarray(bias_rad_s, dtype=float)
        if (self.axis.shape != (3,) or not np.isfinite(self.axis).all()
                or not np.isclose(np.linalg.norm(self.axis), 1) or bias.shape != (3,)
                or not np.isfinite(bias).all()):
            raise ValueError("Roll stream requires a finite unit axis and three-axis stationary bias")
        self.projected_bias = float(bias @ self.axis)
        self.geometry = CenteredRollWarp(size, zoom)
        super().__init__(offset_ns, sink, request=self.geometry.request, camera_rate=self._roll_rate,
                         lookahead=lookahead, strength=strength, frame_capacity=frame_capacity,
                         imu_capacity=imu_capacity)

    def _roll_rate(self, rate: NDArray[np.float64]) -> NDArray[np.float64]:
        return np.array([0., 0., float(rate @ self.axis) - self.projected_bias])
