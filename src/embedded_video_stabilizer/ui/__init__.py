"""Optional minimal processed-frame preview through FFplay's SDL KMSDRM backend."""

from contextlib import suppress
import os
from pathlib import Path
import shutil
import subprocess

import cv2
from numpy.typing import NDArray

from embedded_video_stabilizer.ui.preview_pipe import FramePipe

DIAGNOSTIC_LABEL = "DIAGNOSTIC WARP — CAMERA/IMU UNCALIBRATED"
BYPASS_LABEL = "LIVE BYPASS — CAMERA/IMU UNCALIBRATED"


def paint_label(frame: NDArray, label: str) -> None:
    left, right = label.split(" — ")
    style = (cv2.FONT_HERSHEY_SIMPLEX, 0.52, (255, 255, 255, 255), 1, cv2.LINE_AA)
    width = cv2.getTextSize(left, style[0], style[1], style[3])[0][0]
    cv2.rectangle(frame, (0, 0), (frame.shape[1]-1, 27), (24, 24, 24, 255), -1)
    cv2.putText(frame, left, (8, 19), *style)
    cv2.line(frame, (13+width, 14), (25+width, 14), style[2], 1, cv2.LINE_AA)
    cv2.putText(frame, right, (30+width, 19), *style)


class ProcessedPreview:
    """Own FFplay and an independent writer for the matched BGRA preview."""

    def __init__(self, target: Path, size: tuple[int, int], fps: int) -> None:
        self.target, self.size, self.fps = target, size, fps
        self.transport: FramePipe | None = None
        self.process_failed = False
        self.returncode: int | None = None
        self.cancelled = False

    @property
    def submitted(self) -> int:
        return self.transport.written if self.transport is not None else 0

    @property
    def dropped(self) -> int:
        if self.transport is None:
            return 0
        return self.transport.rejected + self.transport.discarded

    @property
    def failed(self) -> bool:
        return self.process_failed or (self.transport is not None and self.transport.error is not None)

    def __enter__(self) -> "ProcessedPreview":
        if not shutil.which("ffplay"):
            raise RuntimeError("HDMI preview BLOCKED: ffplay is unavailable")
        width, height = self.size
        with self.target.open("x", encoding="utf-8") as log:
            self._process = subprocess.Popen([
                "ffplay", "-loglevel", "warning", "-autoexit", "-fs", "-an", "-vf", "setpts=0",
                "-f", "rawvideo", "-pixel_format", "bgra",
                "-video_size", f"{width}x{height}", "-framerate", str(self.fps), "pipe:0",
            ], env=os.environ | {"SDL_VIDEODRIVER": "kmsdrm"}, stdin=subprocess.PIPE, bufsize=0,
                stdout=subprocess.DEVNULL, stderr=log)
        try:
            self.transport = FramePipe(self._process.stdin.fileno(), width*height*4,
                                       reader_alive=lambda: self._process.poll() is None)
        except BaseException:
            self.process_failed = True
            self._stop_reader()
            self._process.stdin.close()
            raise
        return self

    def submit(self, frame: NDArray, *, source_ns: int | None = None) -> None:
        width, height = self.size
        if frame.shape != (height, width, 4) or frame.dtype.name != "uint8" or self.transport is None:
            raise ValueError("Preview requires a matching BGRA frame and an open writer")
        self.transport.submit(frame.tobytes(), source_ns=source_ns)

    def report(self) -> dict:
        metrics = self.transport.report() if self.transport is not None else {"complete_accounting": False}
        return metrics | {
            "pipe_submitted": self.submitted, "pipe_dropped": self.dropped, "pipe_failed": self.failed,
            "reader_returncode": self.returncode, "physical_display_latency_ns": None,
            "physical_display_confirmed": None,
        }

    def _stop_reader(self) -> None:
        if self._process.poll() is None:
            self._process.kill()
        with suppress(subprocess.TimeoutExpired):
            self._process.wait(timeout=1)
        self.returncode = self._process.returncode

    def __exit__(self, *exc) -> None:
        assert self.transport is not None
        self.cancelled |= exc[0] is not None
        if not self.transport.close(cancel=self.cancelled):
            self.process_failed = True
        if self.failed:
            # A failed/blocked partial frame is never followed by another frame or by
            # a clean EOF to a still-running reader.
            self._stop_reader()
            self.transport.close(cancel=True)
        with suppress(BrokenPipeError):
            self._process.stdin.close()
        if not self.failed:
            try:
                self.returncode = self._process.wait(timeout=2)
                self.process_failed = self.returncode != 0
            except subprocess.TimeoutExpired:
                self.process_failed = True
                self._stop_reader()
