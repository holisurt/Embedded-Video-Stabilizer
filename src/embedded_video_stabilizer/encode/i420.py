"""Explicit I420 conversion backends for reproducible encoder comparisons."""

import ctypes as c
import sys

import cv2
import numpy as np
from numpy.typing import NDArray


class I420Converter:
    """Convert B,G,R,X byte order to planar Y,U,V with reusable storage."""

    def __init__(self, size: tuple[int, int], backend: str) -> None:
        width, height = size
        self.size = size
        self.backend = backend
        self.output = np.empty((height*3//2, width), dtype=np.uint8)
        self._function = None
        if backend == "libyuv":
            if sys.byteorder != "little":
                raise RuntimeError("libyuv ARGB byte order requires a little-endian runtime")
            self._library = c.CDLL("libyuv.so.0")
            self._function = self._library.ARGBToI420
            self._function.argtypes = [c.c_void_p, c.c_int]*4 + [c.c_int, c.c_int]
            self._function.restype = c.c_int
            y = self.output.ctypes.data
            area = width*height
            self._destination = (y, width, y+area, width//2, y+area+area//4, width//2, width, height)
        elif backend != "opencv":
            raise ValueError("I420 backend must be opencv or libyuv")

    def convert(self, source: NDArray[np.uint8]) -> NDArray[np.uint8]:
        width, height = self.size
        if source.dtype != np.uint8 or source.shape != (height, width, 4):
            raise ValueError("I420 conversion requires a matching uint8 BGRA/BGRX frame")
        if self._function is None:
            cv2.cvtColor(source, cv2.COLOR_BGRA2YUV_I420, dst=self.output)
        else:
            if (source.strides[1:] != (4, 1) or not width*4 <= source.strides[0] < 2**31
                    or not source.flags.c_contiguous):
                raise ValueError("libyuv requires a contiguous BGRA plane")
            status = self._function(source.ctypes.data, source.strides[0], *self._destination)
            if status:
                raise RuntimeError(f"libyuv ARGBToI420 failed ({status})")
        return self.output
