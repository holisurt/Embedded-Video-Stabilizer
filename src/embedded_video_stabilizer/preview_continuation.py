"""Narrow, explicitly reviewed bridge from the accepted headless checkpoint to HDMI."""

from hashlib import sha256
import json
from pathlib import Path

from embedded_video_stabilizer import day3
from embedded_video_stabilizer.recording import profile_git_state, read_json

HEADLESS_REVISION = "3bc8010865f649c1ae44ebfa0b61f636ed0de36d"
HEADLESS_EVALUATION = "b9a2e1eec3f96da06f54cabf9d0490e57a558774e61d24388d3438fa5b189e5d"
HEADLESS_STAGES = ("baseline", "reference", "motion", "verify-motion", "quality", "evaluate")
MOVING_HEADLESS = ("motion", "quality")
OFFLINE_HEADLESS = ("verify-motion", "evaluate")
CONTINUATION_STAGES = ("preview-review", "preview-stationary", "demo", "evaluate-demo")
# Hashes derived from the original Git tree. Only these runtime paths may change.
PREVIEW_FILES = {
    'src/embedded_video_stabilizer/day3.py': '184500e154366bd77505412a835d7b81db655f552c666d9516f8935e39a1e1d1',
    'src/embedded_video_stabilizer/live_roll_media.py': '190fb6de9d8998055887034d2ac6ab87a96049bf79c8f4fcaebd57c0a0a3939d',
    'src/embedded_video_stabilizer/native_live.py': 'c3b0abbfdf690c3a0ada8c0c39e02e8b3135a62bfb89dbca9b00a66bee063873',
    'src/embedded_video_stabilizer/preview_continuation.py': None,
    'src/embedded_video_stabilizer/ui/__init__.py': '8ff086c89329a1602cd6d61a7bc1975e2b87ab60fa41fd2bbf45f4bd1590a856',
    'src/embedded_video_stabilizer/ui/preview_pipe.py': None,
    'src/embedded_video_stabilizer/ui/preview_probe.py': None,
}
PROTECTED_TREE_SHA256 = "73e0d560f940dee20b914750cd34f63013ebb63f1a274ecf84bde9662098352a"


def digest_json(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def runtime_scope(root: Path) -> dict:
    git_state = profile_git_state()
    revision = git_state["revision"]
    if not revision or git_state["working_tree_dirty"] or revision == HEADLESS_REVISION:
        raise day3.Blocked("Review the committed preview release or its deployed Git archive")
    protected = {}
    for directory in ("src", "configs", "native"):
        for path in (root / directory).rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                rel = path.relative_to(root).as_posix()
                if rel not in PREVIEW_FILES:
                    protected[rel] = day3.digest(path)
    fingerprint = digest_json(protected)
    if fingerprint != PROTECTED_TREE_SHA256:
        raise ValueError("Preview continuation detected a change outside its reviewed runtime scope")
    changes = {}
    for path, original in PREVIEW_FILES.items():
        current = day3.digest(root / path)
        if current != original:
            changes[path] = {"accepted_sha256": original, "preview_sha256": current}
    return {"accepted_revision": HEADLESS_REVISION, "preview_revision": revision,
            "unchanged_runtime_sha256": fingerprint, "runtime_diff": changes}


def accepted_headless(suite: Path, context: dict) -> dict[str, str]:
    if day3.digest(suite / "evaluate/SHA256SUMS") != HEADLESS_EVALUATION:
        raise day3.Blocked("Use the pinned Technical Lead-accepted headless evaluation")
    verified = {}
    previous = None
    for stage in HEADLESS_STAGES:
        directory = suite / stage
        digest = day3.checked_evidence(directory, f"native-gpu-{stage}")
        meta = read_json(directory / "experiment.json")
        inputs = meta["inputs"]
        if (meta["git"]["revision"] != HEADLESS_REVISION or inputs["context"] != context
                or inputs["stage"] != stage or inputs["prior_manifest_sha256"] != previous
                or (stage not in OFFLINE_HEADLESS and inputs.get("operator_ready") is not True)
                or (stage in MOVING_HEADLESS and inputs.get("approved_predecessor_sha256") != previous)):
            raise ValueError(f"Accepted headless predecessor chain disagrees at {stage}")
        verified[stage] = previous = digest
    if verified["evaluate"] != HEADLESS_EVALUATION:
        raise ValueError("Accepted headless evaluation seal changed during review")
    return verified


def review(suite: Path, context: dict, *, root: Path | None = None) -> dict:
    scope = runtime_scope(root if root is not None else Path(__file__).resolve().parents[2])
    verified = accepted_headless(suite, context)
    result = scope | {"accepted_headless_manifests": verified,
                      "accepted_evaluation_manifest_sha256": HEADLESS_EVALUATION,
                      "raw_qualification_manifest_sha256": context["raw_qualification_manifest_sha256"]}
    return result | {"preview_scope_sha256": digest_json(result)}
