"""Tests for durable Validator Evidence store, integrity, subset checks, and HTTP API."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

import pytest
from schedule_validator.model import (
    VALIDATOR_ID,
    VALIDATOR_VERSION,
    CandidateReport,
    Status,
    ValidationReport,
)
from schedule_validator.store import (
    InMemoryValidationEvidenceStore,
    ValidationEvidenceConflict,
    build_bound_validation_evidence,
)

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
DIGEST = "sha256:" + ("a" * 64)
REV_FP = "rev-fp-v1:" + ("b" * 64)


def _plan_wire(
    *,
    lot_id: str = "LOT-1",
    visit_id: str = "VIS-1",
    eq_id: str = "EQ-1",
    tamper_digest: bool = False,
) -> dict[str, object]:
    body: dict[str, object] = {
        "contract_version": "scheduler.recovery-plan.v1",
        "recovery_plan_id": "plan-1",
        "world_id": "DEMO-WORLD",
        "candidate_schedules": [
            {
                "candidate_id": "cand-1",
                "assignments": [
                    {"lot_id": lot_id, "visit_id": visit_id, "equipment_id": eq_id}
                ],
            }
        ],
    }
    raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    body["content_digest"] = (
        "sha256:" + ("f" * 64)
        if tamper_digest
        else "sha256:" + hashlib.sha256(raw).hexdigest()
    )
    return body


def _report(plan_wire: dict[str, object]) -> ValidationReport:
    return ValidationReport(
        status=Status.VALID,
        validator_id=VALIDATOR_ID,
        validator_version=VALIDATOR_VERSION,
        checked_at=NOW,
        world_id="DEMO-WORLD",
        snapshot_revision=DIGEST,
        plan_id="plan-1",
        plan_content_digest=str(plan_wire["content_digest"]),
        recommended_candidate_id="cand-1",
        plan_violations=(),
        candidates=(CandidateReport("cand-1", Status.VALID, ()),),
        unverified=(),
    )


def test_bound_evidence_verifies_digest_and_subset_and_immutability() -> None:
    plan = _plan_wire()
    record = build_bound_validation_evidence(
        evidence_id="ev-1",
        report=_report(plan),
        plan_wire=plan,
        proposal_id="prop-1",
        schedule_id="sched-1",
        schedule_revision="sched-r1",
        world_id="DEMO-WORLD",
        run_id="run-1",
        branch_id="PRIMARY",
        source_revision_id=REV_FP,
        source_digest=DIGEST,
        canonical_lot_visit_pairs=frozenset({("LOT-1", "VIS-1")}),
        canonical_equipment_ids=frozenset({"EQ-1"}),
    )
    assert record.payload["status"] == "VALID"
    assert record.payload["plan_digest_integrity"] == "VERIFIED"

    store = InMemoryValidationEvidenceStore()
    assert store.save(record).evidence_digest == record.evidence_digest

    # Out-of-scope entity forces INVALID
    bad_plan = _plan_wire(eq_id="EQ-PHANTOM")
    bad_record = build_bound_validation_evidence(
        evidence_id="ev-1",
        report=_report(bad_plan),
        plan_wire=bad_plan,
        proposal_id="prop-1",
        schedule_id="sched-1",
        schedule_revision="sched-r1",
        world_id="DEMO-WORLD",
        run_id="run-1",
        branch_id="PRIMARY",
        source_revision_id=REV_FP,
        source_digest=DIGEST,
        canonical_lot_visit_pairs=frozenset({("LOT-1", "VIS-1")}),
        canonical_equipment_ids=frozenset({"EQ-1"}),
    )
    assert bad_record.payload["status"] == "INVALID"
    with pytest.raises(ValidationEvidenceConflict):
        store.save(bad_record)

    # Tampered plan content_digest forces INVALID and UNVERIFIED
    tampered = _plan_wire(tamper_digest=True)
    tampered_record = build_bound_validation_evidence(
        evidence_id="ev-tampered",
        report=_report(tampered),
        plan_wire=tampered,
        proposal_id="prop-1",
        schedule_id="sched-1",
        schedule_revision="sched-r1",
        world_id="DEMO-WORLD",
        run_id="run-1",
        branch_id="PRIMARY",
        source_revision_id=REV_FP,
        source_digest=DIGEST,
    )
    assert tampered_record.payload["status"] == "INVALID"
    assert tampered_record.payload["plan_digest_integrity"] == "UNVERIFIED"
