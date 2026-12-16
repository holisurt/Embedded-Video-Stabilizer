#!/usr/bin/env python3
"""Host-only preview transport comparison using a controlled reader, without FFplay."""

import argparse
from collections import Counter
import fcntl
import json
import os
import subprocess
from threading import Thread
from time import monotonic, sleep
from types import SimpleNamespace

import numpy as np

from embedded_video_stabilizer.ui.preview_pipe import FramePipe

SIZE = (960, 270)
FRAME_BYTES = SIZE[0]*SIZE[1]*4
FPS = 30


def controlled_reader(fd: int, burst_bytes: int, delay_s: float, result: dict) -> None:
    pending = bytearray()
    ids = []
    bytes_read = corruption = burst = 0
    with os.fdopen(fd, "rb", buffering=0) as reader:
        while chunk := reader.read(65536):
            bytes_read += len(chunk)
            pending.extend(chunk)
            while len(pending) >= FRAME_BYTES:
                frame = pending[:FRAME_BYTES]
                del pending[:FRAME_BYTES]
                index = int.from_bytes(frame[:4], "little")
                ids.append(index)
                corruption += frame.count(index % 251, 4) != FRAME_BYTES-4
            burst += len(chunk)
            if delay_s and burst >= burst_bytes:
                sleep(delay_s)
                burst = 0
    result.update(bytes_read=bytes_read, ids=ids, corrupted=corruption, trailing_bytes=len(pending))


def run(frames, *, pipe_bytes, burst_bytes, delay_s, legacy=None):
    rfd, wfd = os.pipe()
    fcntl.fcntl(wfd, fcntl.F_SETPIPE_SZ, pipe_bytes)
    capacity = fcntl.fcntl(wfd, fcntl.F_GETPIPE_SZ)
    observed = {}
    reader = Thread(target=controlled_reader, args=(rfd, burst_bytes, delay_s, observed))
    reader.start()
    stream = os.fdopen(wfd, "wb", buffering=0)
    if legacy is not None:
        sender = legacy(None, SIZE, FPS)
        sender._fd, sender._pending = wfd, memoryview(b"")
        sender._process = SimpleNamespace(stdin=stream, wait=lambda timeout: 0)
        os.set_blocking(wfd, False)
    else:
        sender = FramePipe(wfd, FRAME_BYTES)
    epoch = monotonic()
    latencies = []
    last = epoch
    intervals = []
    for i in range(frames):
        frame = np.full((SIZE[1], SIZE[0], 4), i % 251, dtype=np.uint8)
        frame.ravel()[:4] = list(i.to_bytes(4, "little"))
        sleep(max(0, epoch+i/FPS-monotonic()))
        start = monotonic()
        if i:
            intervals.append(start-last)
        last = start
        sender.submit(frame if legacy is not None else frame.tobytes())
        latencies.append(monotonic()-start)
    if legacy is not None:
        sender.__exit__(None, None, None)
        report = {"fully_written": sender.submitted, "dropped": sender.dropped, "pipe_failed": sender.failed}
    else:
        assert sender.close()
        report = sender.report()
        stream.close()
    reader.join(3)
    if reader.is_alive():
        raise RuntimeError("Controlled reader did not reach EOF")
    ids = observed.pop("ids")
    counters = Counter(ids)
    assert all(0 <= index < frames for index in ids)
    assert all(n == 1 for n in counters.values()) and sorted(ids) == ids
    assert len(ids) == report["fully_written"]
    assert observed["bytes_read"] == len(ids)*FRAME_BYTES+observed["trailing_bytes"]
    if legacy is None:
        assert observed["corrupted"] == observed["trailing_bytes"] == 0
        assert report["complete_accounting"] and report["bytes_written"] == observed["bytes_read"]
    return report | observed | {
        "input_frames": frames, "pipe_capacity_bytes": capacity, "reader_burst_bytes": burst_bytes, "reader_delay_s": delay_s,
        "max_submit_ms": max(latencies)*1e3, "producer_hz": (frames-1)/sum(intervals),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy-revision", default="3bc8010865f649c1ae44ebfa0b61f636ed0de36d")
    parser.add_argument("--frames", type=int, default=90)
    parser.add_argument("--pipe-bytes", type=int, default=4096)
    args = parser.parse_args()
    if args.frames < 2:
        parser.error("At least two frames are required")
    source = subprocess.check_output(
        ["git", "show", f"{args.legacy_revision}:src/embedded_video_stabilizer/ui/__init__.py"], text=True,
    )
    old = {}
    exec(compile(source, "<legacy-ui>", "exec"), old)
    scenarios = {
        "fast_reader": (0, 0.), "bursty_reader": (256*1024, .002), "slow_reader": (64*1024, .010),
    }
    result = {name: {version: run(args.frames, pipe_bytes=args.pipe_bytes, burst_bytes=burst, delay_s=delay, legacy=cls)
                     for version, cls in (("legacy", old["ProcessedPreview"]), ("async", None))}
              for name, (burst, delay) in scenarios.items()}
    print(json.dumps({"format": "960x270 BGRA", "target_fps": FPS, "scenarios": result}, indent=2))


if __name__ == "__main__":
    main()
