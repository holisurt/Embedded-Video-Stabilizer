"""Bridge from the native polling FIFO to the existing Python IMU consumer."""

import ctypes as c
from pathlib import Path
from queue import Full
from threading import Thread

from embedded_video_stabilizer.imu.mpu6050 import ImuObservation, Mpu6050Source, POLL_WAIT_NS


class RawSample(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "id", "ready_ns", "read_start_ns", "read_complete_ns", "poll_count", "poll_wall_ns",
        "max_poll_wall_ns", "wake_excess_ns", "publication_ns", "publish_complete_ns",
        "first_poll_start_ns", "wait_count", "wait_wall_ns",
    )] + [("raw", c.c_int16*7)]


class NativeMpu6050Source(Mpu6050Source):
    """The native worker publishes raw samples without calling Python."""

    def __init__(self, library: Path, **settings) -> None:
        super().__init__(**settings)
        self.library_path = library
        self.native_capacity = self.pending.maxsize
        self.native_peak = 0
        self.native_overflow = 0

    def __enter__(self) -> "NativeMpu6050Source":
        self.lib = c.CDLL(str(self.library_path.resolve()))
        error = c.create_string_buffer(512)
        self.lib.evs_imu_open.argtypes = [c.c_int, c.c_int, c.c_size_t, c.c_int, c.c_char_p, c.c_size_t]
        self.lib.evs_imu_open.restype = c.c_void_p
        self.lib.evs_imu_read.argtypes = [c.c_void_p, c.POINTER(RawSample), c.c_uint, c.c_char_p, c.c_size_t]
        self.lib.evs_imu_read.restype = c.c_int
        self.lib.evs_imu_peak.argtypes = [c.c_void_p]
        self.lib.evs_imu_peak.restype = c.c_size_t
        for name in ("evs_imu_stop", "evs_imu_close"):
            function = getattr(self.lib, name)
            function.argtypes = [c.c_void_p]
            function.restype = None
        self.handle = self.lib.evs_imu_open(self.bus_number, self.address, self.native_capacity,
                                            self.timing is not None, error, len(error))
        if not self.handle:
            raise RuntimeError(error.value.decode(errors="replace"))
        self._thread = Thread(target=self.relay, name="mpu6050-native-relay")
        try:
            self._thread.start()
        except BaseException:
            self.lib.evs_imu_close(self.handle)
            self.handle = None
            raise
        return self

    def relay(self) -> None:
        raw = RawSample()
        error = c.create_string_buffer(512)
        try:
            while True:
                status = self.lib.evs_imu_read(self.handle, c.byref(raw), 50, error, len(error))
                if status == 0:
                    continue
                if status == 2:
                    return
                if status < 0:
                    self.native_overflow = int(status == -2)
                    raise RuntimeError(error.value.decode(errors="replace"))
                item = ImuObservation(raw.id, raw.ready_ns, raw.read_start_ns, raw.read_complete_ns,
                                      tuple(raw.raw))
                self.captured += 1
                label = "queued"
                try:
                    self.pending.put_nowait(item)
                    self.peak = max(self.peak, self.pending.qsize())
                except Full:
                    self.dropped += 1
                    label = "drop_newest"
                if self.timing is None:
                    self.observe(item, label)
                else:
                    details = (raw.poll_count, raw.poll_wall_ns, raw.max_poll_wall_ns, raw.wake_excess_ns,
                               None, None, None, raw.publication_ns, raw.publish_complete_ns, raw.first_poll_start_ns)
                    if self.detailed_timing:
                        details += (raw.wait_count, raw.wait_count*POLL_WAIT_NS, raw.wait_wall_ns, None)
                    self.timing(item, label, details)
        except Exception as error:
            self.error = error
            self.lib.evs_imu_stop(self.handle)

    def __exit__(self, *_exc) -> None:
        self.lib.evs_imu_stop(self.handle)
        self._thread.join()
        self.native_peak = self.lib.evs_imu_peak(self.handle)
        self.lib.evs_imu_close(self.handle)
        self.handle = None
