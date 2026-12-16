"""Bounded asynchronous transport for fixed-size, unframed rawvideo."""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
import os
from selectors import DefaultSelector, EVENT_WRITE
from threading import Condition, Thread
from time import CLOCK_BOOTTIME, clock_gettime_ns, monotonic

WAIT_S = .02
DRAIN_S = 1.0
QUEUE_CAPACITY = 2


def now_ns() -> int:
    return clock_gettime_ns(CLOCK_BOOTTIME)


@dataclass
class Timing:
    count: int = 0
    sum_ns: int = 0
    max_ns: int = 0

    def add(self, duration: int) -> None:
        self.count += 1
        self.sum_ns += duration
        self.max_ns = max(self.max_ns, duration)

    def report(self) -> dict:
        return {"count": self.count, "mean_ns": self.sum_ns / self.count if self.count else None,
                "max_ns": self.max_ns if self.count else None}


@dataclass(frozen=True)
class Packet:
    data: bytes
    source_ns: int | None
    queued_ns: int = field(default_factory=now_ns)


class FramePipe:
    """The writer owns the byte offset. Producers can drop only whole unsent frames."""

    def __init__(self, fd: int, frame_bytes: int, *, capacity: int = QUEUE_CAPACITY,
                 drain_s: float = DRAIN_S, reader_alive: Callable[[], bool] = lambda: True) -> None:
        if capacity < 1 or frame_bytes < 1 or drain_s <= 0:
            raise ValueError("Invalid preview pipe dimensions or drain bound")
        os.set_blocking(fd, False)
        self.fd, self.frame_bytes, self.capacity = fd, frame_bytes, capacity
        self.drain_s, self.reader_alive = drain_s, reader_alive
        self.condition = Condition()
        self.queue: deque[Packet] = deque()
        self.deadline: float | None = None
        self.cancelled = False
        self.error: str | None = None
        self.offered = self.accepted = self.written = self.peak = 0
        self.rejected = self.discarded = self.failed_frames = self.partial_failed_bytes = 0
        self.partial_frames = self.short_writes = self.eagain = self.written_bytes = 0
        self.queue_delay = Timing()
        self.write_span = Timing()
        self.source_age = Timing()
        self.worker = Thread(target=self.run, name="hdmi-preview-writer", daemon=True)
        self.worker.start()

    def submit(self, data: bytes, *, source_ns: int | None = None) -> bool:
        if not isinstance(data, bytes) or len(data) != self.frame_bytes:
            raise ValueError("Preview transport requires one complete immutable frame")
        with self.condition:
            self.offered += 1
            if self.deadline is not None or self.error is not None or len(self.queue) == self.capacity:
                self.rejected += 1
                return False
            self.queue.append(Packet(data, source_ns))
            self.accepted += 1
            self.peak = max(self.peak, len(self.queue))
            self.condition.notify()
            return True

    def close(self, *, cancel: bool = False) -> bool:
        """Wait for the current frame, bounded by the drain deadline."""
        with self.condition:
            if self.deadline is None:
                self.deadline = monotonic() + self.drain_s
            self.cancelled |= cancel
            self.condition.notify_all()
        self.worker.join(self.drain_s + 4*WAIT_S)
        return not self.worker.is_alive()

    def run(self) -> None:
        packet = None
        offset = 0
        started = 0
        try:
            with DefaultSelector() as selector:
                selector.register(self.fd, EVENT_WRITE)
                while True:
                    with self.condition:
                        expired = self.deadline is not None and monotonic() >= self.deadline
                        if self.cancelled or expired:
                            self.discarded += len(self.queue)
                            self.queue.clear()
                            if packet is None or offset == 0:
                                self.discarded += packet is not None
                                return
                            if expired:
                                raise TimeoutError("Preview drain deadline expired within a frame")
                        if packet is None and self.queue:
                            packet = self.queue.popleft()
                            started = now_ns()
                            self.queue_delay.add(started-packet.queued_ns)
                        if packet is None:
                            if self.deadline is not None:
                                return
                            if not self.reader_alive():
                                raise BrokenPipeError("Preview reader exited")
                            self.condition.wait(WAIT_S)
                            continue
                    try:
                        count = os.write(self.fd, memoryview(packet.data)[offset:])
                    except BlockingIOError:
                        self.eagain += 1
                        selector.select(WAIT_S)
                        continue
                    if count <= 0:
                        raise BrokenPipeError("Preview pipe made no progress")
                    if count < self.frame_bytes-offset:
                        self.short_writes += 1
                        self.partial_frames += offset == 0
                    offset += count
                    self.written_bytes += count
                    if offset == self.frame_bytes:
                        completed = now_ns()
                        self.written += 1
                        self.write_span.add(completed-started)
                        if packet.source_ns is not None:
                            self.source_age.add(completed-packet.source_ns)
                        packet, offset = None, 0
        except (OSError, ValueError) as error:
            with self.condition:
                self.error = str(error)
                self.failed_frames += packet is not None
                self.partial_failed_bytes = offset
                self.discarded += len(self.queue)
                self.queue.clear()

    def report(self) -> dict:
        dropped = self.rejected+self.discarded
        return {
            "offered": self.offered, "accepted": self.accepted, "fully_written": self.written,
            "dropped": dropped, "rejected_before_enqueue": self.rejected, "discarded_after_enqueue": self.discarded,
            "failed_frames": self.failed_frames, "failed_after_partial_write": int(self.partial_failed_bytes > 0),
            "frames_with_partial_writes": self.partial_frames, "short_writes": self.short_writes, "eagain": self.eagain,
            "frame_bytes": self.frame_bytes, "bytes_written": self.written_bytes, "partial_failed_bytes": self.partial_failed_bytes,
            "queue_capacity": self.capacity, "queue_high_water": self.peak,
            "enqueue_to_writer_start": self.queue_delay.report(), "writer_start_to_full_write": self.write_span.report(),
            "sensor_to_pipe_complete": self.source_age.report(),
            "complete_accounting": (
                not self.worker.is_alive() and self.offered == self.accepted+self.rejected
                and self.accepted == self.written+self.discarded+self.failed_frames
                and self.written_bytes == self.written*self.frame_bytes+self.partial_failed_bytes
            ),
            "cancelled": self.cancelled, "writer_error": self.error,
        }
