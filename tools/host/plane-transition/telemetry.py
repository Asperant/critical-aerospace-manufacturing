#!/usr/bin/python3
"""Sanitized failure and rejection telemetry (CHG-107 / F-010).

Records DENIED and UNAVAILABLE outcomes with typed failure categories,
never logging tokens, authorization headers, or raw secret-bearing payloads.
"""

import datetime as dt
import fcntl
import json
import os
from pathlib import Path
from typing import Any

DEFAULT_TELEMETRY_LOG = Path("/var/log/cap-plane-transition/failures.jsonl")
MAX_LOG_BYTES = 10 * 1024 * 1024  # 10 MiB bounded rotation

FAILURE_CATEGORIES = {
    "GITHUB_AUTH_HTTP_401": ("HTTP_401", "AUTH_FAILURE"),
    "GITHUB_PROFILE_LOGIN_MISMATCH": ("AUTH_FAILURE", "AUTH_FAILURE"),
    "GITHUB_READ_TIMEOUT": ("NETWORK_TIMEOUT", "NETWORK_TIMEOUT"),
    "PROFILE_UID_MISMATCH": ("AUTHORIZATION_FAILURE", "AUTHORIZATION_FAILURE"),
    "WRONG_OR_NON_CANONICAL_OWNER": ("OWNERSHIP_MISMATCH", "OWNERSHIP_MISMATCH"),
    "CONCURRENT_PLANE_CHANGE": ("CONCURRENCY_CONFLICT", "CONCURRENCY_CONFLICT"),
    "CONCURRENT_GITHUB_CHANGE": ("CONCURRENCY_CONFLICT", "CONCURRENCY_CONFLICT"),
    "POLICY_DIGEST_MISMATCH": ("POLICY_MISMATCH", "POLICY_MISMATCH"),
    "CANONICAL_POLICY_REFRESH_REQUIRED": ("POLICY_MISMATCH", "POLICY_MISMATCH"),
    "REMOTE_CANONICAL_SOURCE_UNAVAILABLE_POLICY_REFRESH_REQUIRED": (
        "POLICY_MISMATCH",
        "POLICY_MISMATCH",
    ),
    "DONE_ACCEPTANCE_NOT_VERIFIED": ("MISSING_EVIDENCE", "MISSING_EVIDENCE"),
    "WP_OWNED_ACCEPTANCE_NOT_PASS": ("MISSING_EVIDENCE", "MISSING_EVIDENCE"),
    "PREPARATION_SOURCE_NOT_ANCESTOR": ("STALE_EVIDENCE", "STALE_EVIDENCE"),
    "LEASE_CONFLICT": ("CONCURRENCY_CONFLICT", "CONCURRENCY_CONFLICT"),
    "VERIFIED": ("SUCCESS", "SUCCESS"),
}


def classify_reason(reason_code: str) -> str:
    if reason_code in FAILURE_CATEGORIES:
        return FAILURE_CATEGORIES[reason_code][0]
    if reason_code.startswith("LEASE_CONFLICT"):
        return "CONCURRENCY_CONFLICT"
    if "401" in reason_code:
        return "HTTP_401"
    if "403" in reason_code:
        return "HTTP_403"
    if "429" in reason_code:
        return "HTTP_429"
    if "500" in reason_code or "502" in reason_code or "503" in reason_code:
        return "HTTP_5XX"
    if "TIMEOUT" in reason_code:
        return "NETWORK_TIMEOUT"
    if "MALFORMED" in reason_code or "INVALID_RESPONSE" in reason_code:
        return "INVALID_RESPONSE"
    if "EVIDENCE" in reason_code or "ACCEPTANCE" in reason_code:
        return "MISSING_EVIDENCE"
    if "OWNER" in reason_code or "UID" in reason_code:
        return "AUTHORIZATION_FAILURE"
    if "POLICY" in reason_code:
        return "POLICY_MISMATCH"
    if "CONCURRENT" in reason_code or "CONFLICT" in reason_code:
        return "CONCURRENCY_CONFLICT"
    return "INTERNAL_ERROR"


def record_failure(
    *,
    operation: str,
    profile: str | None,
    wp_id: str | None,
    result: str,
    reason_code: str,
    duration_ms: int | None = None,
    log_path: Path = DEFAULT_TELEMETRY_LOG,
) -> dict[str, Any]:
    entry = {
        "timestamp": dt.datetime.now(dt.UTC).isoformat(),
        "operation": str(operation),
        "profile": profile,
        "wp_id": wp_id,
        "result": result,
        "reason_code": str(reason_code),
        "category": classify_reason(str(reason_code)),
    }
    if duration_ms is not None:
        entry["duration_ms"] = int(duration_ms)
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(
            log_path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            if log_path.exists() and log_path.stat().st_size > MAX_LOG_BYTES:
                rotated = log_path.with_suffix(".jsonl.1")
                os.replace(log_path, rotated)
            handle.write(json.dumps(entry, ensure_ascii=True, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        pass  # Telemetry must never crash the caller or leak exception payloads.
    return entry



def emit_telemetry(
    *,
    operation: str,
    profile: str | None,
    wp_id: str | None,
    result: str,
    reason_code: str,
    duration_ms: int | None = None,
    log_path: Path = DEFAULT_TELEMETRY_LOG,
) -> dict[str, Any]:
    """Emit a sanitized governance outcome event (DENIED, UNAVAILABLE, or SUCCESS)."""
    return record_failure(
        operation=operation,
        profile=profile,
        wp_id=wp_id,
        result=result,
        reason_code=reason_code,
        duration_ms=duration_ms,
        log_path=log_path,
    )
