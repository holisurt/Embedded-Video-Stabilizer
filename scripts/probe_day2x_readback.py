#!/usr/bin/env python3
"""Compare one- and two-slot experimental PBO rings with frame-order checks."""

from argparse import ArgumentParser
import ctypes as c
from pathlib import Path

from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.recording import write_json

parser = ArgumentParser(description=__doc__)
parser.add_argument("library", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()
with NativeWarp(args.library, (1280, 720)) as warp:
    probe = warp.library.evs_pbo_ring_probe
    probe.argtypes = [c.c_void_p, c.c_int, c.c_int, c.POINTER(c.c_uint64)]
    probe.restype = c.c_int
    records = []
    for depth in (1, 2, 2, 1):
        elapsed = c.c_uint64()
        n = 180
        status = probe(warp._handle, depth, n, c.byref(elapsed))
        if status != 0 or not elapsed.value:
            raise RuntimeError(f"Ring depth {depth} failed frame-ID or transfer validation: {status}")
        records.append({"slots": depth, "frames": n, "wall_s": elapsed.value/1e9,
                        "frames_per_s": n*1e9/elapsed.value})
    write_json(args.output, {"renderer": warp.renderer, "graphics": warp.graphics_info, "runs": records})
    print(records)
