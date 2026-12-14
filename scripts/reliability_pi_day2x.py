#!/usr/bin/env python3
"""Controlled Pi restart and supervised 720p live-diagnostic reliability tests."""

import argparse
import csv
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from time import CLOCK_BOOTTIME, clock_gettime_ns, monotonic, sleep, time_ns

from embedded_video_stabilizer.telemetry import pi_health

MIB = 1024**2
GIB = 1024**3


def command(profile: str, mode: str, target: Path, duration_s: int, *, overload=False) -> list[str]:
    args = [sys.executable, "-m", "embedded_video_stabilizer.hybrid", "--profile", profile, "run",
            mode, str(target), "--seconds", str(duration_s)]
    if overload:
        args.extend(["--overload-ms", "90"])
    return args


def load_report(target: Path) -> dict:
    path = target / "report.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text())


def terminate(child: subprocess.Popen) -> int:
    if child.poll() is None:
        child.send_signal(signal.SIGINT)
        try:
            return child.wait(timeout=45)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
    return child.wait(timeout=5)


def restart_cycles(root: Path) -> dict:
    results = []
    schedule = ("360p", "540p", "720p", "540p", "360p") * 2
    for i, profile in enumerate(schedule, 1):
        interrupt = {4: "startup", 8: "processing"}.get(i)
        target = root / f"cycle-{i:02d}-{profile}"
        duration = 8 if interrupt else 2
        mode = "LIVE_DIAGNOSTIC_WARP"
        with target.with_suffix(".log").open("x") as log:
            child = subprocess.Popen(command(profile, mode, target, duration),
                                     stdout=log, stderr=log, start_new_session=True)
            delivered = False
            try:
                if interrupt:
                    marker = target / ("imu.csv" if interrupt == "startup" else "pipeline_frames.csv")
                    deadline = monotonic()+12
                    while child.poll() is None and monotonic() < deadline:
                        if marker.is_file() and (interrupt == "startup" or marker.stat().st_size > 0):
                            child.send_signal(signal.SIGINT)
                            delivered = True
                            break
                        sleep(0.05)
                status = child.wait(timeout=45)
            finally:
                if child.poll() is None:
                    terminate(child)
        report = load_report(target)
        promised = "SKIPPED" if interrupt else "PASS"
        output = report.get("output") or {}
        decode = (output.get("h264") or {}).get("decoded_frames", 0)
        passed = (status == 0 and report.get("acceptance") == promised
                  and report.get("frame_accounting_complete") is True
                  and (not interrupt or delivered)
                  and (interrupt == "startup" or decode == output.get("processed_frames") and decode > 0))
        results.append({"cycle": i, "profile": profile, "expected_interrupt": interrupt,
                        "observed_interrupt": delivered, "exit": status, "decoded": decode, "pass": passed})
        if not passed:
            break
    overload = None
    if len(results) == 10 and all(r["pass"] for r in results):
        target = root / "overload-360p"
        with target.with_suffix(".log").open("x") as log:
            child = subprocess.Popen(command("360p", "LIVE_DIAGNOSTIC_WARP", target, 4, overload=True),
                                     stdout=log, stderr=log, start_new_session=True)
            try:
                status = child.wait(timeout=45)
            finally:
                if child.poll() is None:
                    terminate(child)
        report = load_report(target)
        overload = {"exit": status, "camera": report.get("camera"), "output": report.get("output"),
                    "pass": status == 0 and report.get("acceptance") == "PASS"}
    return {"cycles": results, "overload": overload,
            "acceptance": "PASS" if overload and overload["pass"] else "FAIL"}


def read_health() -> tuple[float, int]:
    health = pi_health()
    temperature, throttled = health["temperature"], health["throttled"]
    if temperature is None or throttled is None:
        raise RuntimeError("Pi vcgencmd temperature and throttling evidence is required")
    return float(temperature.removeprefix("temp=").removesuffix("'C")), int(throttled.split("=")[1], 16)


def process_rss(pid: int) -> tuple[int, int]:
    def rss(p: int) -> int:
        try:
            status = Path(f"/proc/{p}/status").read_text()
        except FileNotFoundError:
            return 0
        return next((int(line.split()[1]) for line in status.splitlines() if line.startswith("VmRSS:")), 0)

    try:
        children = Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
    except FileNotFoundError:
        children = []
    return rss(pid), sum(rss(int(p)) for p in children)


def safety_reason(temp: float, flags: int, initial_flags: int, disk_free: int,
                  rss_kib: int, warm_rss_kib: int | None) -> str | None:
    if temp >= 75:
        return "temperature reached 75 C"
    if flags & 0xf or (flags & ~initial_flags & 0xf0000):
        return "current or newly recorded power/thermal event"
    if disk_free < GIB:
        return "less than 1 GiB remains"
    if rss_kib > 1_200*1024 or (warm_rss_kib is not None and rss_kib-warm_rss_kib > 256*1024):
        return "RSS crossed the bounded growth limit"
    return None


def host_activity() -> tuple:
    """Read low-rate system counters without changing the safety decision."""
    try:
        with Path("/proc/stat").open() as stream:
            cpu = [int(value) for value in stream.readline().split()[1:9]]
        cpu_values = (sum(cpu), cpu[3], cpu[4])
    except (OSError, ValueError, IndexError):
        cpu_values = (None,) * 3
    try:
        pressures = Path("/proc/pressure/io").read_text().splitlines()
        io_stall_us = int(next(line.rsplit("total=", 1)[1] for line in pressures if line.startswith("some ")))
    except (OSError, ValueError, IndexError, StopIteration):
        io_stall_us = None
    try:
        wanted = ("nr_dirty", "nr_writeback", "pgmajfault")
        vm = dict(line.split() for line in Path("/proc/vmstat").read_text().splitlines())
        vm_values = tuple(int(vm[key]) for key in wanted)
    except (OSError, ValueError, KeyError):
        vm_values = (None,) * 3
    return cpu_values + (io_stall_us,) + vm_values


def soak(root: Path, duration_s: int) -> dict:
    free = shutil.disk_usage(root).free
    # Allow double the requested 4 Mbps, sensor/stage metadata, and a 1 GiB reserve.
    needed = duration_s * 1_250_000 + GIB
    temp, initial_flags = read_health()
    reason = safety_reason(temp, initial_flags, initial_flags, free, 0, None)
    if free < needed or reason:
        return {"acceptance": "BLOCKED", "stop_reason": reason or "storage preflight failed",
                "required_free_bytes": needed, "free_bytes": free, "initial_flags": hex(initial_flags)}
    target = root / "live720"
    warm_rss = None
    status = None
    with (root / "watchdog.csv").open("x", newline="", encoding="utf-8") as samples, (
        root / "console.log"
    ).open("x", encoding="utf-8") as log:
        writer = csv.writer(samples)
        writer.writerow(("unix_ns", "elapsed_s", "temperature_c", "flags", "free_bytes", "python_rss_kib",
                         "children_rss_kib", "boottime_ns", "cpu_total_ticks", "cpu_idle_ticks", "cpu_iowait_ticks",
                         "io_stall_us", "dirty_pages", "writeback_pages", "major_faults"))
        child = subprocess.Popen(command("720p", "LIVE_DIAGNOSTIC_WARP", target, duration_s),
                                 stdout=log, stderr=log, start_new_session=True)
        started = monotonic()
        try:
            while child.poll() is None:
                elapsed = monotonic()-started
                own, dependents = process_rss(child.pid)
                temp, flags = read_health()
                free = shutil.disk_usage(root).free
                writer.writerow((time_ns(), elapsed, temp, hex(flags), free, own, dependents,
                                 clock_gettime_ns(CLOCK_BOOTTIME), *host_activity()))
                samples.flush()
                if elapsed > 60 and warm_rss is None:
                    warm_rss = own+dependents
                reason = safety_reason(temp, flags, initial_flags, free, own+dependents, warm_rss)
                if reason or elapsed > duration_s+360:
                    reason = reason or "capture and verification deadline exceeded"
                    status = terminate(child)
                    break
                sleep(5)
            if status is None:
                status = child.wait()
        except (RuntimeError, ValueError, OSError) as error:
            reason = str(error)
        finally:
            if child.poll() is None:
                terminate(child)
    report = load_report(target)
    cam = report.get("camera") or {}
    output = report.get("output") or {}
    encoder = output.get("h264") or {}
    expected = duration_s*30
    passed = (
        status == 0 and reason is None and report.get("acceptance") == "PASS"
        and cam.get("count") == output.get("processed_frames") == encoder.get("decoded_frames") == expected
        and cam.get("sequence_gaps") == cam.get("queue_drops") == 0
    )
    return {"acceptance": "PASS" if passed else "FAIL", "stop_reason": reason, "exit": status,
            "expected_frames": expected, "initial_flags": hex(initial_flags), "duration_s": duration_s,
            "camera": cam, "imu": report.get("imu"), "imu_timing_target": report.get("imu_timing_target"),
            "output": output, "metrics": report.get("metrics")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("cycles", "sustain"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--seconds", type=int, default=900, choices=(30, 900, 1800))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    report = restart_cycles(args.output) if args.mode == "cycles" else soak(args.output, args.seconds)
    (args.output / "reliability.json").write_text(json.dumps(report, indent=2)+"\n")
    print(args.output, report["acceptance"])
    sys.exit(0 if report["acceptance"] == "PASS" else 1)


if __name__ == "__main__":
    main()
