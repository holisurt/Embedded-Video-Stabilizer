"""Synchronous NumPy bridge to the Day 2 C++17 EGL/GLES warp."""

import ctypes as c
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from embedded_video_stabilizer.stab.warp import WarpRequest
from embedded_video_stabilizer.sync import integer


class NativeTiming(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "frame_id", "upload_submit_ns", "draw_submit_ns", "readback_ns",
    )]

    def as_dict(self) -> dict[str, int]:
        return {name: getattr(self, name) for name, _ in self._fields_}


class NativeWarp:
    """Own one thread-affine context. Returned pixels are reused on the next call."""

    def __init__(self, library: Path, size: tuple[int, int], *, require_v3d: bool = True) -> None:
        self.library = c.CDLL(str(library.resolve()))
        self.size = tuple(integer(dimension, "GPU dimension") for dimension in size)
        if len(self.size) != 2 or any(not 0 < dimension < 2**31 for dimension in self.size):
            raise ValueError("GPU dimensions exceed the signed C ABI range")
        self.require_v3d = require_v3d
        self._handle = c.c_void_p()
        self._error = c.create_string_buffer(1024)
        self._output: NDArray[np.uint8] | None = None
        self.library.evs_create.argtypes = [
            c.c_int, c.c_int, c.c_int, c.POINTER(c.c_void_p), c.c_char_p, c.c_size_t,
        ]
        self.library.evs_renderer.argtypes = [c.c_void_p]
        self.library.evs_renderer.restype = c.c_char_p
        self.library.evs_graphics_info.argtypes = [c.c_void_p]
        self.library.evs_graphics_info.restype = c.c_char_p
        self.library.evs_destroy.argtypes = [c.c_void_p]
        self.library.evs_process.argtypes = [
            c.c_void_p, c.c_uint64, c.c_int, c.c_void_p, c.c_size_t, c.c_int,
            c.c_int, c.c_void_p, c.c_size_t, c.c_int, c.c_void_p, c.POINTER(NativeTiming),
            c.c_char_p, c.c_size_t,
        ]

    def __enter__(self) -> "NativeWarp":
        if self._handle:
            raise RuntimeError("Native warp context is already active")
        self._check(self.library.evs_create(*self.size, int(self.require_v3d), c.byref(self._handle),
                                            self._error, len(self._error)))
        try:
            self._output = np.empty((self.size[1], self.size[0], 4), dtype=np.uint8)
        except BaseException:
            self.__exit__()
            raise
        return self

    @property
    def renderer(self) -> str:
        label = self.library.evs_renderer(self._handle)
        if not label:
            raise RuntimeError("Native warp context is closed")
        return label.decode()

    @property
    def graphics_info(self) -> str:
        value = self.library.evs_graphics_info(self._handle)
        if not value:
            raise RuntimeError("Native warp context is closed")
        return value.decode()

    def _check(self, status: int) -> None:
        if status:
            raise RuntimeError(f"Native warp status {status}: {self._error.value.decode(errors='replace')}")

    def process(
        self, frame: NDArray[np.uint8], request: WarpRequest, *, frame_id: int
    ) -> tuple[NDArray[np.uint8], NativeTiming]:
        width, height = self.size
        if (self._output is None or not self._handle or request.image_size_px != self.size
                or frame.shape != (height, width, 4) or frame.dtype != np.uint8
                or frame.strides[1:] != (4, 1) or not width*4 <= frame.strides[0] < 2**31
                or frame.strides[0] % 4):
            raise ValueError("Native warp requires matching geometry and positive BGRX plane strides")
        if not 0 <= frame_id < 2**64:
            raise ValueError("Native frame ID exceeds uint64 range")
        inverse = np.ascontiguousarray(request.output_to_source, dtype=np.float64)
        timing = NativeTiming()
        input_length = (height-1)*frame.strides[0] + width*4
        if not frame.flags.owndata:
            owner = frame
            while isinstance(owner.base, np.ndarray):
                owner = owner.base
            try:
                storage = owner if owner.flags.owndata else np.frombuffer(owner.base, dtype=np.uint8)
            except (TypeError, ValueError, BufferError) as error:
                raise ValueError("GPU plane storage extent cannot be verified") from error
            if not 0 <= frame.ctypes.data-storage.ctypes.data <= storage.nbytes-input_length:
                raise ValueError("GPU plane exceeds its backing buffer")
        self._check(self.library.evs_process(
            self._handle, frame_id, 1, frame.ctypes.data, input_length, frame.strides[0],
            2, self._output.ctypes.data, self._output.nbytes, self._output.strides[0],
            inverse.ctypes.data, c.byref(timing), self._error, len(self._error),
        ))
        return self._output, timing

    def __exit__(self, *_exc) -> None:
        if self._handle:
            status = self.library.evs_destroy(self._handle)
            if status:
                raise RuntimeError(f"Native context cleanup failed with status {status}")
            self._handle = c.c_void_p()
            self._output = None
