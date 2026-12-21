#!/usr/bin/env python3
"""Package only the reviewed Day 2 and Day 2+ engineering evidence."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[2]
BENCHMARK_REVISION = "daa69496e054c581aed22fd91ad74b085866f02b"
HANDOFF_REVISION = "fffb8b6afcf6c6ccdb7f26e281807ea3f9fa3806"
TEXT = {".md", ".toml", ".json", ".csv", ".log", ".txt"}
STRICT_PRIVATE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{20,}|github_pat_|\bAKIA[A-Z0-9]{16}")


def sanitize(data: bytes) -> bytes:
    text = data.decode("utf-8")
    if STRICT_PRIVATE.search(text):
        raise ValueError("Credential-like content in reviewed list")
    text = str(text).replace(str(ROOT), "<HOST_WORKSPACE>")
    text = re.sub(r"/home/[^/\s'\";]+", "<HOME>", text)
    text = re.sub(r"\b[\w.-]+@raspberrypi\.local\b", "<CONFIRMED_PI_ENDPOINT>", text)
    return text.encode()


def package(output: Path, *, final: bool) -> None:
    cases: list[tuple[Path, str]] = [
        (p, "Reviewed project handoff") for p in sorted((ROOT / "reports/handoff").glob("D[12]-*.md"))
    ]
    cases += [(p, "Benchmark configuration") for p in sorted((ROOT / "configs").glob("*.toml"))]
    for name in ("pi-long", "pi-short", "pi-sustained", "pi-optimized"):
        cases += [(p, "Sanitized host copy of Pi platform evidence")
                  for p in sorted((ROOT / "outputs/day2" / name).rglob("*")) if p.suffix in TEXT]
    cases += [(p, "Allowlisted original Day 2 Pi artifact retrieved by SSH")
              for p in sorted((ROOT / "outputs/day2x/original-pi").rglob("*")) if p.suffix in TEXT]
    kept = (
        "outputs/day2/pi-540p-imu-rejected.csv", "outputs/day2/pi-540p-imu-attempt.log",
        "outputs/day2/close-host-smoke.log", "outputs/day2/pi-deploy-optimized.log",
        "outputs/day2/day1-final.log", "outputs/day2/build/Testing/Temporary/LastTest.log",
        "outputs/day2/build-san/Testing/Temporary/LastTest.log",
        "outputs/day2/pi-followup/day2-long/720p/equivalence/combined_cpu_gpu.png",
        "outputs/day2/pi-followup/day2-long/720p/equivalence/translate_cpu_gpu.png",
        "data/day1-day2-final/shake/raw.mp4", "outputs/day1-day2-final/shake/stabilized.mp4",
        "outputs/day1-day2-final/shake/metrics.json", "outputs/day1-day2-final/shake/comparison.png",
    )
    cases += [(ROOT / p, "Original Day 2 evidence or matching five-second Day 1 synthetic pair") for p in kept]
    if (ROOT / "reports/handoff/D2X-AUDIT-001.md").is_file():
        cases.append((ROOT / "reports/handoff/D2X-AUDIT-001.md", "Audit findings register"))
    if final:
        cases += [(p, "Day 2+ handoff") for p in sorted((ROOT / "reports/handoff").glob("D2X-*.md"))
                  if p.name != "D2X-AUDIT-001.md"]
        for optional in ("host-audit-red.log", "host-audit-final.log", "native-sanitizer-unrestricted.log",
                         "native-sanitizer-final.log", "deploy-experiment.log", "deploy-final.log",
                         "final-host.log", "final-host-check.log", "final-native-host.log", "final-day1.log",
                         "final-host-after-verifier.log", "deploy-verifier.log"):
            cases.append((ROOT / "outputs/day2x" / optional, "Day 2+ verification log"))
        approved = ("final-pi", "baseline", "imu", "algorithm", "experiment")
        cases += [(p, "Sanitized Day 2+ measurement or analytic comparison")
                  for group in approved for p in sorted((ROOT / "outputs/day2x" / group).rglob("*"))
                  if p.suffix in TEXT | {".png"}]
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    delta = subprocess.check_output(
        ["git", "diff", "--name-status", BENCHMARK_REVISION, HANDOFF_REVISION], cwd=ROOT, text=True,
    )
    manifest = {
        "baseline_pi_revision": BENCHMARK_REVISION, "day2_handoff_revision": HANDOFF_REVISION,
        "workspace_head_at_packaging": head, "handoff_delta": delta.splitlines(),
        "privacy": "Explicit evidence allowlist. No live camera footage, user credentials or network logs.",
        "unavailable_or_excluded": [
            "Live video is excluded on purpose. The media pair is labeled synthetic.",
            "No exact hardware gyro sample timestamps or per-frame encoder completion timestamps exist.",
            "Native GPU timer-query measurements were not captured in Day 2.",
        ],
        "members": [], "missing": [],
    }
    if final:
        manifest["unavailable_or_excluded"].append(
            "Full 15-minute IMU CSVs are retained as local ignored raw evidence. This bundle includes the "
            "600-second stationary CSV and the long-run derived gap and timing summaries."
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output, "x:gz") as archive:
        def append(name: str, data: bytes) -> None:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, BytesIO(data))

        for path, origin in cases:
            relative = path.relative_to(ROOT).as_posix()
            if not path.is_file():
                manifest["missing"].append(relative)
                continue
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT) or path.stat().st_size > 25_000_000:
                raise ValueError(f"Unexpected evidence size or path: {relative}")
            data = path.read_bytes()
            if path.suffix in TEXT:
                data = sanitize(data)
            append(relative, data)
            manifest["members"].append({"path": relative, "origin": origin, "sha256": sha256(data).hexdigest()})
        append("MANIFEST.json", json.dumps(manifest, indent=2).encode() + b"\n")
    print(output.resolve(), len(manifest["members"]), "evidence members")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--final", action="store_true")
    arguments = parser.parse_args()
    package(arguments.output, final=arguments.final)
