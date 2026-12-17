"""Persistent V4L2 M2M hardware H.264 encoder with bounded pipe backpressure."""

from contextlib import suppress
import csv
import json
import os
from pathlib import Path
from selectors import DefaultSelector, EVENT_WRITE
import subprocess
from threading import Thread
from time import CLOCK_BOOTTIME, clock_gettime_ns, monotonic, perf_counter_ns

import numpy as np
from numpy.typing import NDArray

from embedded_video_stabilizer.encode.i420 import I420Converter


class HardwareEncoder:
    def __init__(self, target: Path, size: tuple[int, int], *, fps: int, bitrate: int) -> None:
        if min(size) <= 0 or any(d % 2 for d in size) or fps <= 0 or bitrate <= 0:
            raise ValueError("H.264 I420 requires positive even dimensions, FPS and bitrate")
        self.target, self.size, self.fps, self.bitrate = target, size, fps, bitrate
        self.log = target.with_suffix(".ffmpeg.log")
        self.progress = target.with_suffix(".encoder-progress.csv")
        self.first_submit_boottime_ns: int | None = None
        self.last_observed_boottime_ns: int | None = None
        self.progress_error: Exception | None = None
        self.submitted = 0
        self.drain_ns = 0
        self.converter = I420Converter(size, os.environ.get("EVS_I420_BACKEND", "opencv"))

    def input_command(self) -> list[str]:
        width, height = self.size
        return [
            "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "verbose", "-n",
            "-stats_period", "0.5", "-progress", "pipe:1",
            "-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", f"{width}x{height}",
            "-framerate", str(self.fps), "-i", "pipe:0", "-an", "-c:v", "h264_v4l2m2m",
            "-num_output_buffers", "8", "-num_capture_buffers", "8",
            "-b:v", str(self.bitrate), "-pix_fmt", "yuv420p",
        ]

    def command(self) -> list[str]:
        return [*self.input_command(), "-movflags", "+faststart", str(self.target)]

    def __enter__(self) -> "HardwareEncoder":
        with self.log.open("x", encoding="utf-8") as log:
            self._process = subprocess.Popen(self.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=log, bufsize=0)
        selector = None
        try:
            self._fd = self._process.stdin.fileno()
            os.set_blocking(self._fd, False)
            selector = DefaultSelector()
            selector.register(self._fd, EVENT_WRITE)
            self._selector = selector
            self._progress_thread = Thread(target=self._read_progress, name="ffmpeg-progress")
            self._progress_thread.start()
        except BaseException:
            if selector is not None:
                selector.close()
            self._process.kill()
            self._process.wait()
            self._process.stdin.close()
            self._process.stdout.close()
            raise
        return self

    def _read_progress(self) -> None:
        try:
            with self._process.stdout as source, self.progress.open("x", newline="", encoding="utf-8") as log:
                writer = csv.writer(log)
                writer.writerow(("observed_boottime_ns", "encoded_frames", "out_time_us", "progress"))
                item: dict[str, str] = {}
                for line in source:
                    key, separator, value = line.decode(errors="replace").strip().partition("=")
                    if not separator:
                        continue
                    item[key] = value
                    if key == "progress":
                        observed = clock_gettime_ns(CLOCK_BOOTTIME)
                        writer.writerow((observed, item.get("frame"), item.get("out_time_us"), value))
                        self.last_observed_boottime_ns = observed
                        item.clear()
        except (OSError, ValueError) as error:
            self.progress_error = error

    def completion_summary(self) -> dict:
        with self.progress.open(encoding="utf-8", newline="") as file:
            progress = list(csv.DictReader(file))
        steady = [r for r in progress if r["progress"] == "continue" and int(r["encoded_frames"]) > 0]
        rate = None
        span = None
        if len(steady) >= 2:
            first, last = steady[0], steady[-1]
            span = (int(last["observed_boottime_ns"])-int(first["observed_boottime_ns"]))/1e9
            rate = (int(last["encoded_frames"])-int(first["encoded_frames"])) / span if span > 0 else None
        return {
            "clock": "CLOCK_BOOTTIME at FFmpeg progress observation",
            "samples": len(progress), "sampling_period_s": 0.5,
            "steady_encoded_fps_estimate": rate, "steady_sample_span_s": span,
            "first_submission_ns": self.first_submit_boottime_ns,
            "last_progress_observation_ns": self.last_observed_boottime_ns,
            "final_reported_frame_count": int(progress[-1]["encoded_frames"]) if progress else None,
        }

    def submit(self, bgra: NDArray[np.uint8]) -> tuple[int, int]:
        """Convert and synchronously submit a frame. Return conversion and pipe times (ns)."""
        width, height = self.size
        if bgra.shape != (height, width, 4) or bgra.dtype != np.uint8:
            raise ValueError("Encoder requires a matching BGRA/BGRX frame")
        started = perf_counter_ns()
        if self.first_submit_boottime_ns is None:
            self.first_submit_boottime_ns = clock_gettime_ns(CLOCK_BOOTTIME)
        i420 = self.converter.convert(bgra)
        converted = perf_counter_ns()
        self.submit_i420(i420)
        return converted-started, perf_counter_ns()-converted

    def submit_i420(self, i420: NDArray[np.uint8]) -> None:
        """Submit an already converted, contiguous I420 plane to the same encoder."""
        width, height = self.size
        if i420.shape != (height*3//2, width) or i420.dtype != np.uint8 or not i420.flags.c_contiguous:
            raise ValueError("Encoder requires packed uint8 I420 at its configured size")
        if self.first_submit_boottime_ns is None:
            self.first_submit_boottime_ns = clock_gettime_ns(CLOCK_BOOTTIME)
        payload = memoryview(i420).cast("B")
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
                if written <= 0:
                    raise RuntimeError(f"Hardware encoder pipe made no progress. See {self.log}")
                payload = payload[written:]
            if payload and monotonic() >= deadline:
                raise TimeoutError(f"Hardware encoder frame submission exceeded 5 s. See {self.log}")
        self.submitted += 1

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
            self._progress_thread.join(timeout=2)
            if error_type is None:
                raise TimeoutError(f"Hardware encoder drain timed out. See {self.log}") from None
            return
        self.drain_ns = perf_counter_ns()-started
        self._progress_thread.join(timeout=2)
        if error_type is not None:
            return
        if self._progress_thread.is_alive() or self.progress_error is not None:
            raise RuntimeError("Encoder progress observation failed") from self.progress_error
        log_text = self.log.read_text(encoding="utf-8", errors="replace")
        if (result or "h264_v4l2m2m" not in log_text or "Using device /dev/video11" not in log_text
                or "bcm2835-codec" not in log_text):
            raise RuntimeError(f"Required /dev/video11 bcm2835-codec hardware encode failed ({result}). See {self.log}")


def verify_video(path: Path, *, size: tuple[int, int], fps: int, frames: int) -> dict:
    verify_timeout = max(180, 60 + frames / fps)
    result = subprocess.run([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=codec_name,width,height,coded_width,coded_height,avg_frame_rate,bit_rate:format=size",
        "-of", "json", str(path),
    ], check=True, capture_output=True, text=True, timeout=30)
    info = json.loads(result.stdout)
    if not info.get("streams"):
        raise RuntimeError("Encoded output has no video stream")
    stream = info["streams"][0]
    if (
        stream["codec_name"] != "h264" or (stream["width"], stream["height"]) != size
        or stream["avg_frame_rate"] != f"{fps}/1"
    ):
        raise RuntimeError(f"Encoded video differs from submitted profile: {stream}")
    decoded = subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-nostats", "-stats_period", "60",
        "-progress", "pipe:1", "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "null", "-",
    ], check=True, stdout=subprocess.PIPE, text=True, timeout=verify_timeout)
    last_report = decoded.stdout.rsplit("progress=continue\n", 1)[-1].splitlines()
    frame_value = next((line.removeprefix("frame=").strip() for line in last_report
                        if line.startswith("frame=")), "")
    if last_report[-1:] != ["progress=end"] or not frame_value.isdecimal() or int(frame_value) != frames:
        raise RuntimeError(f"Strict decode reported {frame_value or 'unknown'} frames, expected {frames}")
    return stream | {"nb_read_frames": str(frames), "file_size_bytes": int(info["format"]["size"])}
