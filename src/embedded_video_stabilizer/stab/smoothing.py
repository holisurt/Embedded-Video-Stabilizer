"""Bounded fixed-lookahead smoothing of frame-time orientations."""

from collections import deque
from dataclasses import dataclass
from typing import Iterator

import numpy as np
from numpy.typing import ArrayLike

from embedded_video_stabilizer.stab.orientation import Quaternion, normalize, slerp
from embedded_video_stabilizer.sync import integer


@dataclass(frozen=True)
class SmoothedOrientation:
    frame_id: int
    measured: Quaternion
    smoothed: Quaternion


class OrientationSmoother:
    """Emit one pose per input using a clipped, symmetric frame window."""

    def __init__(self, *, lookahead_frames: int, strength: float, queue_capacity: int) -> None:
        window = integer(lookahead_frames, "Lookahead frames")
        capacity = integer(queue_capacity, "Frame queue capacity")
        if window < 0 or capacity <= window or not 0 <= strength <= 1:
            raise ValueError("Smoothing needs nonnegative lookahead, queue space and strength in [0, 1]")
        self._window = window
        self._strength = strength
        self._capacity = capacity
        self._history: deque[Quaternion] = deque(maxlen=window)
        self._pending: deque[Quaternion] = deque()
        self._next_id = 0
        self._closed = False
        self.peak_pending = 0

    def push(self, quaternion: ArrayLike) -> SmoothedOrientation | None:
        if self._closed:
            raise ValueError("Smoothing sequence is closed")
        if len(self._pending) >= self._capacity:
            raise ValueError("Orientation queue overflow")
        self._pending.append(normalize(quaternion))
        self.peak_pending = max(self.peak_pending, len(self._pending))
        if len(self._pending) > self._window:
            return self._emit()
        return None

    def drain(self) -> Iterator[SmoothedOrientation]:
        self._closed = True
        while self._pending:
            yield self._emit()

    def _emit(self) -> SmoothedOrientation:
        measured = self._pending[0]
        window = np.array([*self._history, *self._pending])
        aligned = window * np.where(window @ measured < 0, -1, 1)[:, None]
        smoothed = slerp(measured, normalize(aligned.mean(axis=0)), self._strength)
        self._history.append(self._pending.popleft())
        result = SmoothedOrientation(self._next_id, measured, smoothed)
        self._next_id += 1
        return result
