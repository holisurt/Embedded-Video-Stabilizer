"""Picamera2 capture for the pre-rig diagnostic pipeline."""

from dataclasses import dataclass
from queue import Empty, Full, Queue
from threading import Event
from time import CLOCK_BOOTTIME, clock_gettime_ns
from typing import Callable

import numpy as np
from numpy.typing import NDArray


def boottime_ns() -> int:
    return clock_gettime_ns(CLOCK_BOOTTIME)


@dataclass(frozen=True)
class CameraFrame:
    frame_id: int
    camera_sequence: int | None
    sensor_timestamp_ns: int
    exposure_us: int
    host_observation_ns: int
    scaler_crop: tuple[int, int, int, int] | None
    pixels: NDArray[np.uint8]
    copy_ns: int = 0
    analogue_gain: float | None = None
    digital_gain: float | None = None


class CameraSource:
    """Copy each request's visible BGRX data before libcamera can reuse its buffer."""

    def __init__(
        self, size: tuple[int, int], *, fps: int, capacity: int, rotate_180: bool,
        observe: Callable[[CameraFrame, str], None], limit_frames: int, direct_preview: bool = False,
        verify_transform: bool = False, fixed_exposure_us: int | None = None,
    ) -> None:
        self.size = size
        self.fps = fps
        self.rotate_180 = rotate_180
        self.observe = observe
        self.limit_frames = limit_frames
        self.direct_preview = direct_preview
        self.verify_transform = verify_transform
        self.finished = Event()
        self.pending: Queue[CameraFrame] = Queue(maxsize=capacity)
        if capacity < 1 or fps <= 0 or min(size) <= 0 or limit_frames <= 0:
            raise ValueError("Camera requires valid frame geometry, FPS and queue capacity")
        if fixed_exposure_us is not None and not 0 < fixed_exposure_us < round(1_000_000 / fps):
            raise ValueError("Fixed exposure must be positive and shorter than the camera frame period")
        self.fixed_exposure_us = fixed_exposure_us
        self.error: Exception | None = None
        self.captured = 0
        self.dropped = 0
        self.peak = 0
        self.configuration: dict = {}
        self._camera = None
        self._last_sensor_ns = -1

    def __enter__(self) -> "CameraSource":
        from libcamera import Transform
        from picamera2 import MappedArray, Picamera2, Preview

        camera = Picamera2()
        self._camera = camera
        self._mapped_array = MappedArray
        period_us = round(1_000_000 / self.fps)
        try:
            flipped = int(self.rotate_180)
            requested_transform = Transform(hflip=flipped, vflip=flipped)
            config = camera.create_video_configuration(
                main={"size": self.size, "format": "XRGB8888"},
                transform=requested_transform,
                buffer_count=4, queue=False,
                controls={"FrameDurationLimits": (period_us, period_us)},
            )
            camera.configure(config)
            active = camera.camera_configuration()
            if self.verify_transform and active.get("transform") != requested_transform:
                raise RuntimeError("Active libcamera transform differs from the requested rotation")
            main = active["main"]
            width, height = self.size
            if (tuple(main["size"]) != self.size or main["format"] != "XRGB8888"
                    or main["stride"] < width*4 or main["stride"] % 4
                    or main["framesize"] < main["stride"]*height):
                raise RuntimeError(f"Unexpected negotiated camera stream: {main}")
            self.configuration = {
                "main": main, "sensor": active.get("sensor"), "raw": active.get("raw"),
                "rotation_deg": 180 if self.rotate_180 else 0, "requested_fps": self.fps,
                "libcamera_buffers": active["buffer_count"], "pixel_byte_order": "BGRX",
                "camera_timestamp": "libcamera SensorTimestamp (ns), documented CLOCK_BOOTTIME",
                "host_timestamp": "CLOCK_BOOTTIME at entry to Picamera2 post_callback",
            }
            if self.verify_transform:
                self.configuration["active_transform"] = {"hflip": flipped, "vflip": flipped, "transpose": 0}
            if self.fixed_exposure_us is not None:
                exposure_controls = {
                    "ExposureTimeMode": 1,  # Manual
                    "ExposureTime": self.fixed_exposure_us,
                    "AnalogueGainMode": 0,  # Auto
                }
                missing = exposure_controls.keys() - camera.camera_controls.keys()
                if missing:
                    raise RuntimeError(f"Camera lacks shutter trial controls: {', '.join(sorted(missing))}")
                camera.set_controls(exposure_controls)
            camera.post_callback = self._on_request
            camera.start(show_preview=Preview.DRM if self.direct_preview else False)
        except BaseException:
            camera.close()
            raise
        return self

    def _on_request(self, request) -> None:
        if self.error is not None or self.finished.is_set():
            return
        try:
            observed_ns = boottime_ns()
            metadata = request.get_metadata()
            sensor_ns = int(metadata["SensorTimestamp"])
            if sensor_ns <= self._last_sensor_ns:
                raise RuntimeError("Non-monotonic camera SensorTimestamp")
            self._last_sensor_ns = sensor_ns
            libcamera_request = request.request
            buffer = libcamera_request.buffers.get(request.stream_map["main"])
            sequence = (getattr(buffer.metadata, "sequence", None) if buffer is not None
                        else getattr(libcamera_request, "sequence", None))
            with self._mapped_array(request, "main", write=False) as mapped:
                width, height = self.size
                if (mapped.array.shape != (height, width, 4) or mapped.array.dtype != np.uint8
                        or mapped.array.strides != (self.configuration["main"]["stride"], 4, 1)):
                    raise RuntimeError(f"Unexpected camera plane: {mapped.array.shape}, {mapped.array.strides}")
                copy_start = boottime_ns()
                pixels = mapped.array.copy(order="C")
                copy_ns = boottime_ns()-copy_start
            crop = metadata.get("ScalerCrop")
            if hasattr(crop, "x"):
                crop = (crop.x, crop.y, crop.width, crop.height)
            elif crop is not None:
                crop = tuple(crop)
            analogue_gain = metadata.get("AnalogueGain")
            digital_gain = metadata.get("DigitalGain")
            record = CameraFrame(self.captured, sequence, sensor_ns, int(metadata["ExposureTime"]),
                                 observed_ns, crop, pixels, copy_ns,
                                 analogue_gain=None if analogue_gain is None else float(analogue_gain),
                                 digital_gain=None if digital_gain is None else float(digital_gain))
            self.captured += 1
            status = "queued"
            try:
                self.pending.put_nowait(record)
                self.peak = max(self.peak, self.pending.qsize())
            except Full:
                self.dropped += 1
                status = "drop_newest"
            self.observe(record, status)
            if self.captured == self.limit_frames:
                self.finished.set()
        except Exception as error:
            self.error = error
            self.finished.set()

    def frames(self):
        """Yield queued frames until producer completes; surface errors even after draining."""
        from time import monotonic

        deadline = monotonic() + 3
        while True:
            if self.error is not None:
                raise RuntimeError("Camera capture failed") from self.error
            if self.finished.is_set() and self.pending.empty():
                return
            try:
                frame = self.pending.get(timeout=0.1)
            except Empty:
                if monotonic() >= deadline:
                    raise TimeoutError("Camera frame timeout")
            else:
                yield frame
                deadline = monotonic() + 3

    def __exit__(self, *_exc) -> None:
        if self._camera is not None:
            camera, self._camera = self._camera, None
            try:
                camera.stop()
            finally:
                camera.close()
