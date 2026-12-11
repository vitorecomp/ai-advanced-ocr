"""Result file and run ledger validation, persistence, skip logic, and failure rules."""

import json
import os
import re
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ocrbench.constants import (
    DUPLICATE_ACCURACY_TOLERANCE,
    DUPLICATE_SPEED_REL_TOLERANCE,
    MAX_CRASH_ATTEMPTS,
    MAX_RESUME_ATTEMPTS,
    SCHEMA_VERSION,
    SPEED_MAX_FAILED_PAGE_RATIO,
    VALID_FAILURE_CATEGORIES,
    VALID_RESULT_STATUSES,
    VALID_TEST_KINDS,
)
from ocrbench.errors import ValidationError
from ocrbench.identity import compute_test_key, result_path
from ocrbench.manifests import ScorerManifest

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_FORBIDDEN_KEY_NAMES = frozenset({"project_id", "working_bucket", "state_bucket", "hf_token"})
_FORBIDDEN_TEXT_PATTERNS = (
    re.compile(r"(?:^|[\s'\"(=])/(?:[A-Za-z0-9._-]+/)*(?:home|Users)/[A-Za-z0-9._-]+"),
    re.compile(r"(?:^|[\s'\"(=])[A-Za-z]:\\Users\\[A-Za-z0-9._-]+"),
    re.compile(r"\bhf_[A-Za-z0-9]{10,}\b"),
)


def _check_privacy(obj: Any, path_label: str = "root") -> None:
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if str(k) in _FORBIDDEN_KEY_NAMES:
                raise ValidationError(f"Forbidden key {k!r} found at {path_label}")
            _check_privacy(v, f"{path_label}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _check_privacy(item, f"{path_label}[{idx}]")
    elif isinstance(obj, str):
        for pat in _FORBIDDEN_TEXT_PATTERNS:
            if pat.search(obj):
                raise ValidationError(f"Sensitive identifier pattern found at {path_label}")


def _req_non_neg_int(obj: Mapping[str, Any], key: str, ctx: str) -> int:
    val = obj.get(key)
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        raise ValidationError(f"{ctx}: {key!r} must be an integer >= 0, got {val!r}")
    return val


def _req_non_neg_num(obj: Mapping[str, Any], key: str, ctx: str) -> float:
    val = obj.get(key)
    if isinstance(val, bool) or not isinstance(val, (int, float)) or val < 0:
        raise ValidationError(f"{ctx}: {key!r} must be a number >= 0, got {val!r}")
    return float(val)


def is_speed_slice_valid(pages_processed: int, failed_pages: int) -> bool:
    """Return True if a speed sweep step or pass meets the <= 1% failed page limit."""
    return pages_processed > 0 and (failed_pages / pages_processed) <= SPEED_MAX_FAILED_PAGE_RATIO


def _validate_accuracy(data: Mapping[str, Any], status: str) -> None:
    for key in ("dataset", "dataset_version", "pages", "timings_summary", "raw_outputs"):
        if key not in data:
            raise ValidationError(f"Accuracy result missing required field {key!r}")
    pages = data["pages"]
    if not isinstance(pages, Mapping):
        raise ValidationError("Accuracy result 'pages' must be a mapping")
    total = _req_non_neg_int(pages, "total", "pages")
    succeeded = _req_non_neg_int(pages, "succeeded", "pages")
    failed = _req_non_neg_int(pages, "failed", "pages")
    cutoff = _req_non_neg_int(pages, "cutoff", "pages")
    looped = _req_non_neg_int(pages, "looped", "pages")
    if status == "finished" and succeeded + failed != total:
        raise ValidationError(
            f"pages.succeeded ({succeeded}) + failed ({failed}) != total ({total})"
        )
    if cutoff > total or looped > total:
        raise ValidationError("pages.cutoff and pages.looped cannot exceed pages.total")
    scoring = data.get("scoring")
    if scoring is not None:
        if not isinstance(scoring, Mapping):
            raise ValidationError("Accuracy result 'scoring' must be null or a mapping")
        for s_key in (
            "scorer",
            "scorer_version",
            "scorer_commit",
            "scorer_image_digest",
            "overall",
            "metrics",
        ):
            if s_key not in scoring:
                raise ValidationError(f"Accuracy scoring missing field {s_key!r}")


def _validate_speed(data: Mapping[str, Any], status: str) -> None:
    for key in ("shape", "speed_set_version", "best_pages_in_flight", "startup", "sweep", "passes"):
        if key not in data:
            raise ValidationError(f"Speed result missing required field {key!r}")
    summary = data.get("summary")
    if not isinstance(summary, Mapping):
        raise ValidationError("Speed result 'summary' must be a mapping")
    if status == "finished":
        for key in (
            "pages_per_second_median",
            "pages_per_second_min",
            "pages_per_second_max",
            "latency_p1_median_seconds",
            "latency_p1_p95_seconds",
        ):
            _req_non_neg_num(summary, key, "speed.summary")
        if not isinstance(summary.get("valid"), bool):
            raise ValidationError("speed.summary requires boolean 'valid'")


def _validate_probe(data: Mapping[str, Any]) -> None:
    for key in ("probe_set_version", "pages", "timings_summary", "checks"):
        if key not in data:
            raise ValidationError(f"Probe result missing required field {key!r}")
    if not isinstance(data["checks"], Mapping):
        raise ValidationError("Probe result 'checks' must be a mapping")


def validate_result(data: Mapping[str, Any], *, expected_key: str | None = None) -> dict[str, Any]:
    """Validate result file structure, key integrity, status, and privacy constraints."""
    _check_privacy(data, "result")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValidationError(f"Result requires schema_version={SCHEMA_VERSION}")
    test_key = data.get("test_key")
    if not isinstance(test_key, str) or not _HEX64_RE.match(test_key):
        raise ValidationError(f"Invalid test_key {test_key!r}")
    if expected_key is not None and test_key != expected_key:
        raise ValidationError(f"Result key mismatch: expected {expected_key}, got {test_key}")
    identity = data.get("identity")
    if not isinstance(identity, Mapping):
        raise ValidationError("Result requires mapping 'identity'")
    computed_key = compute_test_key(identity)
    if computed_key != test_key:
        raise ValidationError(f"Identity hash mismatch: computed {computed_key}, stored {test_key}")
    kind = data.get("kind")
    if kind not in VALID_TEST_KINDS or kind != identity.get("kind"):
        raise ValidationError(f"Result kind {kind!r} invalid or disagrees with identity")
    status = data.get("status")
    if status not in VALID_RESULT_STATUSES:
        raise ValidationError(f"Invalid result status {status!r}")
    failure_reason = data.get("failure_reason")
    if status == "finished" and failure_reason is not None:
        raise ValidationError("Finished result must have failure_reason=null")
    if status == "failed_permanent":
        if not isinstance(failure_reason, Mapping):
            raise ValidationError("failed_permanent result requires mapping 'failure_reason'")
        if failure_reason.get("category") not in VALID_FAILURE_CATEGORIES:
            raise ValidationError(f"Invalid failure category {failure_reason.get('category')!r}")
        if not failure_reason.get("message"):
            raise ValidationError("failure_reason requires non-empty 'message'")
    for field in (
        "model",
        "model_version",
        "weights_revisions",
        "image_digest",
        "harness_version",
        "created_at",
        "run_id",
        "execution",
    ):
        if field not in data:
            raise ValidationError(f"Result missing required envelope field {field!r}")
    if not isinstance(data["execution"], Mapping):
        raise ValidationError("Result 'execution' must be a mapping")
    if kind == "accuracy":
        _validate_accuracy(data, status)
    elif kind == "speed":
        _validate_speed(data, status)
    elif kind == "probe":
        _validate_probe(data)
    return dict(data)


def validate_ledger(data: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a per-run ledger dictionary."""
    _check_privacy(data, "ledger")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValidationError(f"Ledger requires schema_version={SCHEMA_VERSION}")
    required = (
        "run_id",
        "started_at",
        "finished_at",
        "mode",
        "tests_planned",
        "tests_completed",
        "tests_failed",
        "estimated_total_cost_usd",
        "machines",
    )
    for key in required:
        if key not in data:
            raise ValidationError(f"Ledger missing required field {key!r}")
    if data["mode"] not in ("cloud", "local"):
        raise ValidationError(f"Ledger mode must be 'cloud' or 'local', got {data['mode']!r}")
    if not isinstance(data["machines"], list):
        raise ValidationError("Ledger 'machines' must be a list")
    return dict(data)


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, sort_keys=False, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def write_result(path: Path, data: Mapping[str, Any]) -> None:
    """Validate and atomically write a result file."""
    _atomic_write_json(path, validate_result(data))


def load_result(path: Path, *, expected_key: str | None = None) -> dict[str, Any]:
    """Read and validate a result JSON file."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Failed to read result file {path}: {exc}") from exc
    if not isinstance(raw, Mapping):
        raise ValidationError(f"Result file {path} must contain a JSON object")
    return validate_result(raw, expected_key=expected_key)


def write_ledger(path: Path, data: Mapping[str, Any]) -> None:
    """Validate and atomically write a run ledger JSON file."""
    _atomic_write_json(path, validate_ledger(data))


def is_test_done(
    results_root: Path,
    identity: Mapping[str, Any],
    *,
    is_private: bool = False,
    force: bool = False,
) -> bool:
    """Return True if a valid finished or permanent-failure result already exists."""
    if force:
        return False
    key = compute_test_key(identity)
    path = result_path(results_root, identity, key, is_private=is_private)
    if not path.is_file():
        return False
    load_result(path, expected_key=key)
    return True


def verify_run_meta_matches_identity(
    run_meta: Mapping[str, Any], identity: Mapping[str, Any]
) -> None:
    """Refuse a result if settings, weights, or manifest digest differ from identity."""
    effective = run_meta.get("effective_settings")
    if effective != identity.get("model_settings"):
        raise ValidationError(
            "run_meta effective_settings disagree with test identity: "
            f"{effective!r} != {identity.get('model_settings')!r}"
        )
    resolved = run_meta.get("weights_resolved")
    if not isinstance(resolved, list):
        raise ValidationError("run_meta missing list 'weights_resolved'")
    resolved_revs = sorted(
        (str(w.get("id", "")), str(w.get("revision", "")))
        for w in resolved
        if isinstance(w, Mapping)
    )
    expected_revs = sorted(
        (str(w.get("id", "")), str(w.get("revision", "")))
        for w in (identity.get("weights_revisions") or [])
        if isinstance(w, Mapping)
    )
    if resolved_revs != expected_revs:
        raise ValidationError(
            f"run_meta weights_resolved {resolved_revs!r} != identity {expected_revs!r}"
        )
    expected_manifest_sha = identity.get("manifest_sha256") or identity.get("speed_set_sha256")
    actual_manifest_sha = run_meta.get("manifest_sha256")
    if expected_manifest_sha != actual_manifest_sha:
        raise ValidationError(
            "run_meta manifest_sha256 disagrees with test identity: "
            f"{actual_manifest_sha!r} != {expected_manifest_sha!r}"
        )


def needs_rescore(
    result_data: Mapping[str, Any],
    scorer: ScorerManifest,
    *,
    scorer_image_digest: str,
    force: bool = False,
) -> bool:
    """Return True if a finished accuracy result must be scored or re-scored."""
    if result_data.get("kind") != "accuracy" or result_data.get("status") != "finished":
        return False
    if force:
        return True
    scoring = result_data.get("scoring")
    if not isinstance(scoring, Mapping):
        return True
    if scoring.get("scorer_commit") != scorer.upstream.get("commit"):
        return True
    return scoring.get("scorer_image_digest") != scorer_image_digest


def should_retry_failed_attempt(attempt_count: int, *, made_progress: bool = False) -> bool:
    """Return True if a failed attempt should be retried instead of promoted to permanent."""
    if attempt_count >= MAX_RESUME_ATTEMPTS:
        return False
    if made_progress:
        return True
    return attempt_count < MAX_CRASH_ATTEMPTS


def classify_failure(
    exit_code: int,
    run_meta: Mapping[str, Any] | None = None,
    stderr: str = "",
    *,
    prior_attempts: int = 0,
    timed_out: bool = False,
    made_progress: bool = False,
) -> tuple[str, dict[str, str] | None]:
    """Classify a container run outcome as 'finished', 'failed_permanent', or 'transient'."""
    is_timeout = timed_out or exit_code == 124
    if exit_code == 0 and not is_timeout:
        if run_meta and run_meta.get("status") == "failed_permanent":
            reason = run_meta.get("failure_reason")
            if isinstance(reason, Mapping) and reason.get("category") in VALID_FAILURE_CATEGORIES:
                return "failed_permanent", {
                    "category": str(reason["category"]),
                    "message": str(reason.get("message", "Permanent failure")),
                    "detail": str(reason.get("detail", "")),
                }
        return "finished", None
    if not is_timeout and (
        exit_code == 2 or (run_meta and run_meta.get("status") == "failed_permanent")
    ):
        reason = run_meta.get("failure_reason") if run_meta else None
        if isinstance(reason, Mapping) and reason.get("category") in VALID_FAILURE_CATEGORIES:
            return "failed_permanent", {
                "category": str(reason["category"]),
                "message": str(reason.get("message", "Permanent failure")),
                "detail": str(reason.get("detail", "")),
            }
        lowered = stderr.lower()
        cat = "oom" if "out of memory" in lowered or "cuda oom" in lowered else "model_error"
        return "failed_permanent", {
            "category": cat,
            "message": f"Runner exited with permanent failure code {exit_code}",
            "detail": stderr.strip()[:500],
        }
    attempt_num = prior_attempts + 1
    if not should_retry_failed_attempt(attempt_num, made_progress=made_progress):
        reason = run_meta.get("failure_reason") if run_meta else None
        if isinstance(reason, Mapping) and reason.get("category") in VALID_FAILURE_CATEGORIES:
            return "failed_permanent", {
                "category": str(reason["category"]),
                "message": str(reason.get("message", "Repeated failure")),
                "detail": str(reason.get("detail", "")),
            }
        cat = "timeout_exceeded" if is_timeout else "crashed"
        return "failed_permanent", {
            "category": cat,
            "message": (
                f"Test reached {attempt_num} failed attempts "
                f"({'timeout' if is_timeout else f'exit {exit_code}'})"
            ),
            "detail": stderr.strip()[:500],
        }
    return "transient", None


def check_duplicate_result(existing: Mapping[str, Any], candidate: Mapping[str, Any]) -> str | None:
    """Compare a duplicate result across projects and return a warning if beyond tolerance."""
    if existing.get("status") != "finished" or candidate.get("status") != "finished":
        return None
    kind = existing.get("kind")
    if kind == "accuracy":
        ex_s = (existing.get("scoring") or {}).get("overall")
        ca_s = (candidate.get("scoring") or {}).get("overall")
        if isinstance(ex_s, (int, float)) and isinstance(ca_s, (int, float)):
            diff = abs(float(ex_s) - float(ca_s))
            if diff > DUPLICATE_ACCURACY_TOLERANCE:
                return (
                    f"Duplicate accuracy result diverges by {diff:.2f} points "
                    f"(>{DUPLICATE_ACCURACY_TOLERANCE})"
                )
    elif kind == "speed":
        ex_p = (existing.get("summary") or {}).get("pages_per_second_median")
        ca_p = (candidate.get("summary") or {}).get("pages_per_second_median")
        if isinstance(ex_p, (int, float)) and isinstance(ca_p, (int, float)) and ex_p > 0:
            rel = abs(float(ex_p) - float(ca_p)) / float(ex_p)
            if rel > DUPLICATE_SPEED_REL_TOLERANCE:
                return (
                    f"Duplicate speed result diverges by {rel * 100:.1f}% "
                    f"(>{DUPLICATE_SPEED_REL_TOLERANCE * 100:.0f}%)"
                )
    return None
