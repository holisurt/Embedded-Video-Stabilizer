"""Persistent V4L2 M2M hardware H.264 encoder with bounded pipe backpressure."""

from contextlib import suppress
import json
import os
from pathlib import Path
from selectors import DefaultSelector, EVENT_WRITE
import subprocess
from time import monotonic, perf_counter_ns

import cv2
import numpy as np
from numpy.typing import NDArray


class HardwareEncoder:
    def __init__(self, target: Path, size: tuple[int, int], *, fps: int, bitrate: int) -> None:
        if min(size) <= 0 or any(d % 2 for d in size) or fps <= 0 or bitrate <= 0:
            raise ValueError("H.264 I420 requires positive even dimensions, FPS and bitrate")
        self.target, self.size, self.fps, self.bitrate = target, size, fps, bitrate
        self.log = target.with_suffix(".ffmpeg.log")
        self.submitted = 0
        self.drain_ns = 0
        self._i420 = np.empty((size[1] * 3 // 2, size[0]), dtype=np.uint8)

    def __enter__(self) -> "HardwareEncoder":
        width, height = self.size
        with self.log.open("x", encoding="utf-8") as log:
            self._process = subprocess.Popen([
                "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "verbose", "-n",
                "-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", f"{width}x{height}",
                "-framerate", str(self.fps), "-i", "pipe:0", "-an", "-c:v", "h264_v4l2m2m",
                "-num_output_buffers", "8", "-num_capture_buffers", "8",
                "-b:v", str(self.bitrate), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(self.target),
            ], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log, bufsize=0)
        self._fd = self._process.stdin.fileno()
        os.set_blocking(self._fd, False)
        self._selector = DefaultSelector()
        self._selector.register(self._fd, EVENT_WRITE)
        return self

    def submit(self, bgra: NDArray[np.uint8]) -> tuple[int, int]:
        """Convert and synchronously submit a frame. Return conversion and pipe times (ns)."""
        width, height = self.size
        if bgra.shape != (height, width, 4) or bgra.dtype != np.uint8:
            raise ValueError("Encoder requires a matching BGRA/BGRX frame")
        started = perf_counter_ns()
        cv2.cvtColor(bgra, cv2.COLOR_BGRA2YUV_I420, dst=self._i420)
        converted = perf_counter_ns()
        payload = memoryview(self._i420).cast("B")
        deadline = monotonic() + 5
        while payload:
            try:
                written = os.write(self._fd, payload)
            except BlockingIOError:
                if not self._selector.select(max(0, deadline-monotonic())):
                    raise TimeoutError(f"Hardware encoder pipe backpressure exceeded 5 s. See {self.log}")
            except BrokenPipeError as error:
                raise RuntimeError(f"Hardware encoder closed its input. See {self.log}") from error
            else:
                payload = payload[written:]
            if payload and monotonic() >= deadline:
                raise TimeoutError(f"Hardware encoder frame submission exceeded 5 s. See {self.log}")
        self.submitted += 1
        return converted-started, perf_counter_ns()-converted

    def __exit__(self, error_type, *_exc) -> None:
        started = perf_counter_ns()
        self._selector.close()
        with suppress(BrokenPipeError):
            self._process.stdin.close()
        try:
            result = self._process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
            if error_type is None:
                raise TimeoutError(f"Hardware encoder drain timed out. See {self.log}") from None
            return
        self.drain_ns = perf_counter_ns()-started
        if error_type is not None:
            return
        log_text = self.log.read_text(encoding="utf-8", errors="replace")
        if (result or "h264_v4l2m2m" not in log_text or "Using device /dev/video11" not in log_text
                or "bcm2835-codec" not in log_text):
            raise RuntimeError(f"Required /dev/video11 bcm2835-codec hardware encode failed ({result}). See {self.log}")


def verify_video(path: Path, *, size: tuple[int, int], fps: int, frames: int) -> dict:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
                   check=True, timeout=180)
    result = subprocess.run([
        "ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
        "stream=codec_name,width,height,coded_width,coded_height,avg_frame_rate,nb_read_frames,bit_rate:format=size",
        "-of", "json", str(path),
    ], check=True, capture_output=True, text=True, timeout=180)
    info = json.loads(result.stdout)
    stream = info["streams"][0]
    if (
        stream["codec_name"] != "h264" or (stream["width"], stream["height"]) != size
        or stream["avg_frame_rate"] != f"{fps}/1" or int(stream["nb_read_frames"]) != frames
    ):
        raise RuntimeError(f"Encoded video differs from submitted profile and frame count: {stream}")
    return stream | {"file_size_bytes": int(info["format"]["size"])}
