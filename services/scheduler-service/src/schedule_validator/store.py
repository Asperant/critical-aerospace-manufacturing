"""Durable Validator Evidence store, digest integrity, and subset validation."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC
from typing import Any

from schedule_validator.model import Status, ValidationReport, Violation


class ValidationEvidenceError(ValueError):
    """Base error for validation evidence persistence and retrieval."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class ValidationEvidenceNotFound(ValidationEvidenceError):
    """Raised when an evidence_id does not exist in the durable store."""


class ValidationEvidenceConflict(ValidationEvidenceError):
    """Raised on immutable evidence overwrite or world/run/branch mismatch."""


def _canonical_json(payload: object) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def verify_plan_content_digest(plan_wire: Mapping[str, Any]) -> bool:
    """Independently verify RecoveryPlan content_digest without trusting self-reports."""
    claimed = plan_wire.get("content_digest")
    if not isinstance(claimed, str) or not claimed.startswith("sha256:"):
        return False
    body = {k: v for k, v in plan_wire.items() if k != "content_digest"}
    expected = "sha256:" + hashlib.sha256(_canonical_json(body)).hexdigest()
    return claimed == expected


def validate_plan_subset_against_canonical_cut(
    plan_wire: Mapping[str, Any],
    *,
    canonical_lot_visit_pairs: frozenset[tuple[str, str]],
    canonical_equipment_ids: frozenset[str],
) -> tuple[Violation, ...]:
    """Verify every candidate assignment uses only entities present in Core's canonical cut."""
    violations: list[Violation] = []
    candidates = plan_wire.get("candidate_schedules")
    if not isinstance(candidates, list) or not candidates:
        return (Violation("SUBSET", "CANDIDATES_MISSING", None),)
    for cand in candidates:
        if not isinstance(cand, Mapping):
            violations.append(Violation("SUBSET", "CANDIDATE_MALFORMED", None))
            continue
        assignments = cand.get("assignments")
        if not isinstance(assignments, list):
            violations.append(
                Violation(
                    "SUBSET", "ASSIGNMENTS_MALFORMED", str(cand.get("candidate_id"))
                )
            )
            continue
        for item in assignments:
            if not isinstance(item, Mapping):
                violations.append(Violation("SUBSET", "ASSIGNMENT_MALFORMED", None))
                continue
            lot_id = item.get("lot_id")
            visit_id = item.get("visit_id")
            eq_id = item.get("equipment_id")
            if (
                not isinstance(lot_id, str)
                or not isinstance(visit_id, str)
                or (lot_id, visit_id) not in canonical_lot_visit_pairs
            ):
                violations.append(
                    Violation(
                        "SUBSET",
                        "LOT_VISIT_OUT_OF_CANONICAL_SCOPE",
                        f"{lot_id}:{visit_id}",
                    )
                )
            if not isinstance(eq_id, str) or eq_id not in canonical_equipment_ids:
                violations.append(
                    Violation(
                        "SUBSET",
                        "EQUIPMENT_OUT_OF_CANONICAL_SCOPE",
                        str(eq_id),
                    )
                )
    return tuple(violations)


@dataclass(frozen=True, slots=True)
class ValidationEvidenceRecord:
    """Immutable durable validation evidence record."""

    evidence_id: str
    evidence_digest: str
    world_id: str
    run_id: str
    branch_id: str
    payload: Mapping[str, Any]


def build_bound_validation_evidence(
    *,
    evidence_id: str,
    report: ValidationReport,
    plan_wire: Mapping[str, Any],
    proposal_id: str,
    schedule_id: str,
    schedule_revision: str,
    world_id: str,
    run_id: str,
    branch_id: str,
    source_revision_id: str,
    source_digest: str,
    active_schedule_id: str | None = None,
    active_schedule_revision: str | None = None,
    canonical_lot_visit_pairs: frozenset[tuple[str, str]] | None = None,
    canonical_equipment_ids: frozenset[str] | None = None,
) -> ValidationEvidenceRecord:
    """Build an immutable, exact-bound validation evidence record."""
    if report.checked_at is None:
        raise ValidationEvidenceError("CHECKED_AT_REQUIRED")
    digest_ok = verify_plan_content_digest(plan_wire)
    subset_violations: tuple[Violation, ...] = ()
    if canonical_lot_visit_pairs is not None and canonical_equipment_ids is not None:
        subset_violations = validate_plan_subset_against_canonical_cut(
            plan_wire,
            canonical_lot_visit_pairs=canonical_lot_visit_pairs,
            canonical_equipment_ids=canonical_equipment_ids,
        )

    all_plan_violations = tuple(report.plan_violations) + subset_violations
    bindings_complete = all(
        isinstance(v, str) and bool(v.strip())
        for v in (
            evidence_id,
            proposal_id,
            schedule_id,
            schedule_revision,
            world_id,
            run_id,
            branch_id,
            source_revision_id,
            source_digest,
        )
    )
    if report.status is Status.INVALID or not digest_ok or subset_violations:
        status = Status.INVALID
    elif not bindings_complete or report.world_id != world_id:
        status = Status.INCOMPLETE
    else:
        status = Status.VALID

    checked_at = report.checked_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
    payload: dict[str, Any] = {
        "contract_version": "scheduler.schedule-validation-evidence.v1",
        "evidence_id": evidence_id,
        "validator_id": report.validator_id,
        "validator_version": report.validator_version,
        "checked_at": checked_at,
        "status": status.value,
        "proposal_id": proposal_id,
        "schedule_id": schedule_id,
        "schedule_revision": schedule_revision,
        "world_id": world_id,
        "run_id": run_id,
        "branch_id": branch_id,
        "source_revision": source_revision_id,
        "source_digest": source_digest,
        "source_binding": {
            "world_id": world_id,
            "run_id": run_id,
            "branch_id": branch_id,
            "snapshot_revision": source_digest,
            "source_revision_id": source_revision_id,
            "active_schedule_id": active_schedule_id,
            "active_schedule_revision": active_schedule_revision,
            "plan_id": report.plan_id,
            "plan_content_digest": report.plan_content_digest,
            "candidate_id": report.recommended_candidate_id,
        },
        "plan_violations": [
            {"scope": v.scope, "code": v.code, "subject": v.subject}
            for v in all_plan_violations
        ],
        "candidate_reports": [
            {
                "candidate_id": c.candidate_id,
                "status": c.status.value,
                "violations": [
                    {"scope": v.scope, "code": v.code, "subject": v.subject}
                    for v in c.violations
                ],
            }
            for c in report.candidates
        ],
        "unverified": sorted(set(report.unverified)),
        "plan_digest_integrity": "VERIFIED" if digest_ok else "UNVERIFIED",
    }
    evidence_digest = "sha256:" + hashlib.sha256(_canonical_json(payload)).hexdigest()
    payload["evidence_digest"] = evidence_digest
    return ValidationEvidenceRecord(
        evidence_id=evidence_id,
        evidence_digest=evidence_digest,
        world_id=world_id,
        run_id=run_id,
        branch_id=branch_id,
        payload=payload,
    )


class InMemoryValidationEvidenceStore:
    """Append-only, immutable validation evidence store."""

    def __init__(self) -> None:
        self._records: dict[str, ValidationEvidenceRecord] = {}

    def save(self, record: ValidationEvidenceRecord) -> ValidationEvidenceRecord:
        existing = self._records.get(record.evidence_id)
        if existing is not None:
            if existing.evidence_digest != record.evidence_digest:
                raise ValidationEvidenceConflict("EVIDENCE_IMMUTABILITY_CONFLICT")
            return existing
        self._records[record.evidence_id] = record
        return record

    def get(
        self,
        evidence_id: str,
        *,
        world_id: str,
        run_id: str,
        branch_id: str,
    ) -> ValidationEvidenceRecord:
        record = self._records.get(evidence_id)
        if record is None:
            raise ValidationEvidenceNotFound("VALIDATION_EVIDENCE_NOT_FOUND")
        if (record.world_id, record.run_id, record.branch_id) != (
            world_id,
            run_id,
            branch_id,
        ):
            raise ValidationEvidenceConflict("VALIDATION_EVIDENCE_CONTEXT_MISMATCH")
        return record

    def list_for_context(
        self,
        *,
        world_id: str,
        run_id: str,
        branch_id: str,
        limit: int = 10,
    ) -> list[ValidationEvidenceRecord]:
        return [
            rec
            for rec in reversed(list(self._records.values()))
            if (rec.world_id, rec.run_id, rec.branch_id)
            == (world_id, run_id, branch_id)
        ][:limit]
