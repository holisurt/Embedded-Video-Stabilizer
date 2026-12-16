"""Bounded paired output for the approved native GPU verification workload."""

from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread

import cv2
import numpy as np

from embedded_video_stabilizer.capture import boottime_ns
from embedded_video_stabilizer.encode import HardwareEncoder, verify_video
from embedded_video_stabilizer.encode.i420 import I420Converter
from embedded_video_stabilizer.recording import frame_pts_ns, write_json, write_rows
from embedded_video_stabilizer.telemetry import percentiles_ns
from embedded_video_stabilizer.ui import ProcessedPreview, paint_label

# Absorb one clipped 15-frame smoothing tail and three queued pairs of headroom.
PAIR_CAPACITY = 18
PAIR_HEADER = ("frame_id", "sensor_ns", "observed_ns", "gpu_done_ns", "container_pts_ns",
               "enqueued_ns", "converted_ns")


@dataclass(frozen=True)
class PendingPair:
    frame_id: int
    sensor_ns: int
    observed_ns: int
    gpu_done_ns: int
    enqueued_ns: int
    raw: np.ndarray
    stabilized: np.ndarray


class PairedOutput:
    """Keep one short take of I420 pairs. One worker owns conversion and optional HDMI."""

    def __init__(self, size: tuple[int, int], frames: int, fps: int, *, preview: Path | None = None,
                 converter_factory=I420Converter, capacity: int = PAIR_CAPACITY, memory_available: int | None = None):
        self.size, self.frames, self.fps = size, frames, fps
        width, height = size
        if frames <= 0 or capacity < 1 or width < 2 or height < 2 or width % 2 or height % 2:
            raise ValueError("Invalid paired output dimensions or capacity")
        self.arena_bytes = 2*frames*width*height*3//2
        if memory_available is None:
            meminfo = Path("/proc/meminfo").read_text().splitlines()
            memory_available = next(int(line.split()[1])*1024 for line in meminfo if line.startswith("MemAvailable:"))
        if memory_available < self.arena_bytes + 512*1024**2:
            raise ValueError("Insufficient available memory for the fixed dual I420 arena plus 512 MiB headroom")
        self.planes = np.empty((2, frames, height*3//2, width), dtype=np.uint8)
        # Touch each page before the measured sensor/GPU window.
        self.planes.fill(0)
        self.converter = converter_factory(size, "libyuv")
        self.queue: Queue[PendingPair] = Queue(capacity)
        self.preview = ProcessedPreview(preview, (width, height//2), fps) if preview is not None else None
        self.ready, self.closing, self.cancel = Event(), Event(), Event()
        self.failure: Exception | None = None
        self.records: list[tuple[int, ...]] = []
        self.peak = self.submitted = 0
        self.overflow_id: int | None = None

    def __enter__(self):
        self.worker = Thread(target=self.run, name="roll-paired-output")
        self.worker.start()
        try:
            self.ready.wait()
            self.check()
        except BaseException:
            self.cancel.set()
            self.closing.set()
            self.worker.join()
            raise
        return self

    def check(self):
        if self.failure is not None:
            raise RuntimeError("Paired output worker failed") from self.failure

    def __call__(self, processed) -> None:
        self.check()
        source = processed.source
        if self.submitted >= self.frames or source.frame_id != self.submitted:
            raise ValueError("Paired output received a skipped, duplicate or out-of-range source frame ID")
        # Camera ownership already transferred to this immutable source buffer.
        # GPU readback uses reusable scratch memory and needs its own copy.
        pair = PendingPair(source.frame_id, source.sensor_ns, source.observed_ns, processed.completion_boottime_ns,
                           boottime_ns(), source.pixels, processed.pixels.copy())
        try:
            self.queue.put_nowait(pair)
        except Full as error:
            self.overflow_id = source.frame_id
            raise RuntimeError("Paired optical output queue is full") from error
        self.peak = max(self.peak, self.queue.qsize())
        self.submitted += 1

    def run(self):
        try:
            with (self.preview if self.preview is not None else nullcontext()) as preview:
                self.ready.set()
                while not self.cancel.is_set() and not (self.closing.is_set() and self.queue.empty()):
                    try:
                        pair = self.queue.get(timeout=.01)
                    except Empty:
                        continue
                    i = pair.frame_id
                    self.planes[0, i] = self.converter.convert(pair.raw)
                    self.planes[1, i] = self.converter.convert(pair.stabilized)
                    self.records.append((i, pair.sensor_ns, pair.observed_ns, pair.gpu_done_ns,
                                         frame_pts_ns(i, self.fps), pair.enqueued_ns, boottime_ns()))
                    if preview is not None:
                        preview.submit(comparison(pair.raw, pair.stabilized, half_size=True))
                        if preview.failed:
                            raise RuntimeError("HDMI FFplay pipe failed")
            if self.preview is not None and self.preview.failed and not self.cancel.is_set():
                raise RuntimeError("HDMI FFplay exited unsuccessfully")
        except Exception as error:
            self.failure = error
        finally:
            self.ready.set()

    def __exit__(self, exc_type, *_):
        if exc_type is not None:
            self.cancel.set()
        self.closing.set()
        self.worker.join()
        if exc_type is None:
            self.check()

    def report(self, target: Path) -> dict:
        write_rows(target / "paired-frames.csv", PAIR_HEADER, self.records)
        return {
            "submitted": self.submitted, "retained": len(self.records), "queue_capacity": self.queue.maxsize,
            "submitted_without_retained_pair": self.submitted-len(self.records),
            "queued_peak": self.peak, "overflow_frame_id": self.overflow_id, "i420_arena_bytes": self.arena_bytes,
            "gpu_done_to_paired_i420": percentiles_ns(row[6]-row[3] for row in self.records),
            "failure": str(self.failure) if self.failure is not None else None,
            "preview": None if self.preview is None else {
                "pipe_submitted": self.preview.submitted, "pipe_dropped": self.preview.dropped,
                "pipe_failed": self.preview.failed, "physical_display_latency_ns": None,
                "physical_display_confirmed": None,
            },
        }

    def encode(self, target: Path, bitrate: int, check_health, *, encoder_factory=HardwareEncoder,
               verifier=verify_video) -> dict:
        if len(self.records) != self.frames or self.failure is not None:
            raise ValueError("Encoding requires a complete, ordered paired take")
        result = {}
        for i, name in enumerate(("raw", "stabilized")):
            path = target / f"{name}.mp4"
            ledger = []
            with encoder_factory(path, self.size, fps=self.fps, bitrate=bitrate) as encoder:
                for row, plane in zip(self.records, self.planes[i], strict=True):
                    check_health()
                    started = boottime_ns()
                    encoder.submit_i420(plane)
                    ledger.append((row[0], row[4], started, boottime_ns()))
            write_rows(target / f"{name}-encoder-input.csv",
                       ("frame_id", "container_pts_ns", "submit_start_ns", "submit_end_ns"), ledger)
            result[name] = {
                "encoded": verifier(path, size=self.size, fps=self.fps, frames=self.frames),
                "progress": encoder.completion_summary(), "process_drain_ns": encoder.drain_ns,
                "pipe_submit_timing": percentiles_ns(end-start for _, _, start, end in ledger),
            }
            write_json(target / "post-capture-encoding.json", result)
        return result


def comparison(raw: np.ndarray, stabilized: np.ndarray, *, half_size: bool = False, same_crop: bool = False) -> np.ndarray:
    if half_size:
        height, width = raw.shape[:2]
        raw = cv2.resize(raw, (width//2, height//2), interpolation=cv2.INTER_AREA)
        stabilized = cv2.resize(stabilized, (width//2, height//2), interpolation=cv2.INTER_AREA)
    panel = np.concatenate((raw, stabilized), axis=1)
    half = panel.shape[1]//2
    paint_label(panel[:, :half], "RAW — SAME CROP" if same_crop else "RAW — CAMERA")
    paint_label(panel[:, half:], "STABILIZED — GPU ROLL")
    return panel
