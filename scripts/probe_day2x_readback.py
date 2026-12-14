#!/usr/bin/env python3
"""Compare one- and two-slot experimental PBO rings with frame-order checks."""

from argparse import ArgumentParser
import ctypes as c
from pathlib import Path

import numpy as np

from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.recording import write_json

parser = ArgumentParser(description=__doc__)
parser.add_argument("library", type=Path)
parser.add_argument("output", type=Path)
parser.add_argument("--timer-only", action="store_true")
args = parser.parse_args()
with NativeWarp(args.library, (1280, 720)) as warp:
    if args.timer_only:
        gpu_timer = warp.library.evs_timer_probe
        gpu_timer.argtypes = [c.c_void_p, c.c_int, c.POINTER(c.c_uint64)]
        gpu_timer.restype = c.c_int
        samples = (c.c_uint64 * 180)()
        status = gpu_timer(warp._handle, len(samples), samples)
        valid = [ns for ns in samples if ns]
        measures = np.percentile(valid, [50, 95, 99]).tolist() if status == 0 and valid else None
        report = {"status": status, "graphics": warp.graphics_info, "sample_count": len(samples),
                  "valid_samples": len(valid), "queried_draw_elapsed_ns_p50_p95_p99": measures}
        write_json(args.output, report)
        print(report)
        raise SystemExit(0 if measures else 2)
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
