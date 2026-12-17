"""Bounded replay-only decode and BGRX conversion on a persistent worker."""

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import perf_counter_ns
from typing import Iterator

import cv2
import numpy as np
from numpy.typing import NDArray

from embedded_video_stabilizer.recording import decode_video


@dataclass(frozen=True)
class DecodedReplayFrame:
    pixels: NDArray[np.uint8]
    decode_ns: int
    convert_ns: int
    prepare_ns: int = 0
    paired_pixels: NDArray[np.uint8] | None = None


class ReplayDecoder:
    """Decode ahead without touching the sensor timeline or GPU context."""

    def __init__(self, source: Path, size: tuple[int, int], *, fps: int, capacity: int,
                 prepare: Callable[[NDArray[np.uint8]], tuple[NDArray[np.uint8], NDArray[np.uint8]]] | None = None) -> None:
        if capacity < 1:
            raise ValueError("Replay prefetch requires a positive capacity")
        self.source, self.size, self.fps = source, size, fps
        self.frames: Queue[DecodedReplayFrame] = Queue(maxsize=capacity)
        self.capacity = capacity
        self.prepare = prepare
        self.peak = 0
        self._stop = Event()
        self._finished = Event()
        self._error: Exception | None = None

    def __enter__(self) -> "ReplayDecoder":
        self._thread = Thread(target=self._decode, name="replay-decode")
        self._thread.start()
        return self

    def _decode(self) -> None:
        try:
            with closing(decode_video(self.source, self.fps, self.size)) as reader:
                while not self._stop.is_set():
                    started = perf_counter_ns()
                    frame = next(reader, None)
                    if frame is None:
                        return
                    decoded = perf_counter_ns()
                    bgrx = cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA)
                    converted = perf_counter_ns()
                    prepare_ns = 0
                    paired = None
                    if self.prepare is not None:
                        bgrx, paired = self.prepare(bgrx)
                        prepare_ns = perf_counter_ns() - converted
                    record = DecodedReplayFrame(bgrx, decoded - started, converted - decoded, prepare_ns, paired)
                    while not self._stop.is_set():
                        try:
                            self.frames.put(record, timeout=0.1)
                            self.peak = max(self.peak, self.frames.qsize())
                            break
                        except Full:
                            continue
        except Exception as error:
            self._error = error
        finally:
            self._finished.set()

    def __iter__(self) -> Iterator[DecodedReplayFrame]:
        while True:
            if self._error is not None:
                raise RuntimeError("Replay decoder failed") from self._error
            if self._finished.is_set() and self.frames.empty():
                return
            try:
                yield self.frames.get(timeout=0.1)
            except Empty:
                continue

    def __exit__(self, *_exc) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        if self._thread.is_alive():
            raise TimeoutError("Replay decoder worker did not shut down")
