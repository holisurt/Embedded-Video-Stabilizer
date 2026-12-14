"""Day 2 workload timing and observable-loss summaries."""

import resource
import shutil
import subprocess
from time import perf_counter_ns

import numpy as np


def percentiles_ns(values) -> dict[str, float] | None:
    values = list(values)
    if not values:
        return None
    median, p95, p99 = np.percentile(values, [50, 95, 99]) / 1e6
    return {"median_ms": float(median), "p95_ms": float(p95), "p99_ms": float(p99)}


def intervals(timestamps_ns: list[int], *, gap_ns: int) -> dict:
    if len(timestamps_ns) < 2:
        return {"count": len(timestamps_ns), "fps_or_hz": None}
    dt = np.array([b-a for a, b in zip(timestamps_ns, timestamps_ns[1:])], dtype=np.int64)
    return {
        "count": len(timestamps_ns), "fps_or_hz": (len(timestamps_ns)-1)*1e9 / float(dt.sum())
        if dt.sum() > 0 else None,
        "interval_std_ms": float(dt.std()/1e6), "max_interval_ms": float(dt.max()/1e6),
        "non_monotonic": int(np.count_nonzero(dt <= 0)), "gaps_over_limit": int(np.count_nonzero(dt > gap_ns)),
        "intervals": percentiles_ns(dt),
    }


def pi_health() -> dict[str, str | None]:
    out = {"temperature": None, "throttled": None}
    if shutil.which("vcgencmd"):
        for key, command in (("temperature", "measure_temp"), ("throttled", "get_throttled")):
            try:
                result = subprocess.run(["vcgencmd", command], text=True, capture_output=True, timeout=2)
            except subprocess.TimeoutExpired:
                continue
            if result.returncode == 0:
                out[key] = result.stdout.strip()
    return out


def cpu_seconds() -> float:
    records = [resource.getrusage(who) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
    return sum(record.ru_utime + record.ru_stime for record in records)


class WorkloadClock:
    def __init__(self) -> None:
        self.health_start = pi_health()
        self.cpu_start = cpu_seconds()
        self.started_ns = perf_counter_ns()

    def summary(self) -> dict:
        elapsed_s = (perf_counter_ns() - self.started_ns) / 1e9
        return {
            "wall_s": elapsed_s, "mean_cpu_pct_one_core": (cpu_seconds()-self.cpu_start)*100/elapsed_s,
            "peak_python_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "peak_reaped_child_rss_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
            "pi_start": self.health_start, "pi_end": pi_health(),
        }
