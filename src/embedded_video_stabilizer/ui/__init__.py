"""Optional minimal processed-frame preview through FFplay's SDL KMSDRM backend."""

from contextlib import suppress
import os
from pathlib import Path
import shutil
import subprocess
from time import sleep

import cv2
from numpy.typing import NDArray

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
    """Use the processed BGRA plane. Drop preview frames when its pipe is busy."""

    def __init__(self, target: Path, size: tuple[int, int], fps: int) -> None:
        self.target, self.size, self.fps = target, size, fps
        self.submitted = 0
        self.dropped = 0
        self.failed = False

    def __enter__(self) -> "ProcessedPreview":
        if not shutil.which("ffplay"):
            raise RuntimeError("HDMI preview BLOCKED: ffplay is unavailable")
        with self.target.open("x", encoding="utf-8") as log:
            self._process = subprocess.Popen([
                "ffplay", "-loglevel", "warning", "-autoexit", "-fs", "-an", "-vf", "setpts=0",
                "-f", "rawvideo", "-pixel_format", "bgra",
                "-video_size", f"{self.size[0]}x{self.size[1]}", "-framerate", str(self.fps), "pipe:0",
            ], env=os.environ | {"SDL_VIDEODRIVER": "kmsdrm"}, stdin=subprocess.PIPE, bufsize=0,
                stdout=subprocess.DEVNULL, stderr=log)
        self._fd = self._process.stdin.fileno()
        os.set_blocking(self._fd, False)
        self._pending = memoryview(b"")
        return self

    def submit(self, frame: NDArray) -> None:
        if self.failed:
            self.dropped += 1
            return
        if self._pending:
            self._flush()
        if self._pending:
            self.dropped += 1
            return
        # One private pending frame at most, independent of the reusable GPU plane.
        self._pending = memoryview(frame.tobytes())
        self._flush()

    def _flush(self) -> None:
        try:
            while self._pending:
                self._pending = self._pending[os.write(self._fd, self._pending):]
            self.submitted += 1
        except BlockingIOError:
            pass
        except BrokenPipeError:
            self.failed = True
            self.dropped += 1
            self._pending = memoryview(b"")

    def __exit__(self, *_exc) -> None:
        if self._pending and not self.failed:
            for _ in range(50):
                self._flush()
                if not self._pending:
                    break
                sleep(0.01)
        if self._pending:
            self.dropped += 1
        with suppress(BrokenPipeError):
            self._process.stdin.close()
        try:
            self.failed |= self._process.wait(timeout=5) != 0
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
            self.failed = True
