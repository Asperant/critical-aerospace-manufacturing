"""Deterministic wire encoding for independent schedule-validation evidence.

This is an evidence artifact, not a signature or authority grant. Run, branch and
active-schedule provenance are unavailable to this Validator and are emitted as null;
this module never accepts caller assertions for them or derives them from a plan,
snapshot, or Scheduler's self-reported validation result.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from schedule_validator.model import Status, ValidationReport

CONTRACT_VERSION = "scheduler.schedule-validation-evidence.v1"


def _digest(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def _utc(value: datetime) -> str:
    offset = value.utcoffset()
    if offset is None or offset.total_seconds() != 0:
        raise ValueError("checked_at must be UTC")
    return (
        value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
    )


def _identifier(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    if not value or any(char.isspace() for char in value):
        raise ValueError(f"{name} must be a non-empty token")
    return value


def encode_evidence(
    report: ValidationReport,
) -> dict[str, Any]:
    """Encode a report without inventing missing canonical provenance.

    The validator currently has no producer for run/branch/active-schedule facts.
    Those bindings therefore remain null. A VALID status is downgraded to INCOMPLETE
    whenever a required binding is missing; violations retain INVALID priority.
    """
    if report.checked_at is None:
        raise ValueError("a checked_at instant is required to encode evidence")

    world_id = _identifier(report.world_id, "world_id")
    snapshot_revision = _identifier(report.snapshot_revision, "snapshot_revision")
    plan_id = _identifier(report.plan_id, "plan_id")
    content_digest = report.plan_content_digest
    if content_digest is not None and (
        len(content_digest) != 71
        or not content_digest.startswith("sha256:")
        or any(char not in "0123456789abcdef" for char in content_digest[7:])
    ):
        raise ValueError("plan_content_digest must be a sha256 digest")
    candidate_id = _identifier(report.recommended_candidate_id, "candidate_id")

    bindings = {
        "world_id": world_id,
        "run_id": None,
        "branch_id": None,
        "snapshot_revision": snapshot_revision,
        "active_schedule_id": None,
        "active_schedule_revision": None,
        "plan_id": plan_id,
        "plan_content_digest": content_digest,
        "candidate_id": candidate_id,
    }
    missing = [key for key, value in bindings.items() if value is None]
    # The current validator intentionally echoes the Scheduler digest without
    # recomputing its canonical content. Never publish VALID while that remains true,
    # even in a synthetic unit test that monkeypatches coverage gaps away.
    status = Status.INVALID if report.status is Status.INVALID else Status.INCOMPLETE

    payload: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "validator_id": report.validator_id,
        "validator_version": report.validator_version,
        "checked_at": _utc(report.checked_at),
        "status": status.value,
        "source_binding": bindings,
        "plan_violations": [
            {"scope": item.scope, "code": item.code, "subject": item.subject}
            for item in report.plan_violations
        ],
        "candidate_reports": [
            {
                "candidate_id": item.candidate_id,
                "status": item.status.value,
                "violations": [
                    {"scope": issue.scope, "code": issue.code, "subject": issue.subject}
                    for issue in item.violations
                ],
            }
            for item in report.candidates
        ],
        "unverified": sorted(set(report.unverified) | set(missing)),
        "plan_digest_integrity": "UNVERIFIED",
    }
    payload["evidence_digest"] = _digest(payload)
    return payload
