"""Tests for ActivateSchedule@v1 binding in approval-verification-request.v2."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cap_approval_audit.verification import ApprovalVerificationRequest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = json.loads(
    (
        ROOT
        / "packages"
        / "approval-audit"
        / "contracts"
        / "v2"
        / "schedule-activation-verification-request.v2.schema.json"
    ).read_text(encoding="utf-8")
)


def _schedule_binding() -> dict[str, object]:
    expires = (
        (datetime.now(UTC) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
    )
    return {
        "action_type": "ActivateSchedule@v1",
        "action_proposal_id": "proposal-1",
        "proposal_revision": "schedule-rev-4",
        "schedule_candidate_id": "schedule-1",
        "target_revision": "schedule-rev-4",
        "world_id": "DEMO-WORLD",
        "run_id": "run-1",
        "branch_id": "PRIMARY",
        "policy_version": "1.2.0",
        "expires_at": expires,
        "idempotency_key": "idem-1",
        "requested_by": "human-proposer",
        "authority": {
            "risk_class": "CR-3",
            "policy_id": "HITL-AUTHORITY",
            "policy_version": "1.2.0",
            "action_id": "ActivateSchedule",
            "action_version": 1,
            "variant": "INCIDENT_OR_UNCLASSIFIED",
            "authority_level": "L3",
            "decision": "HUMAN_REQUIRED",
            "reason_code": "POLICY_CLASSIFIED",
            "hard_human_required": False,
            "dual_approval_required": False,
            "required_approver_roles": ["MANUFACTURING_OPERATIONS"],
            "required_approval_count": 1,
        },
    }


def test_activate_schedule_v2_schema_and_request_accept_valid_binding() -> None:
    payload = {
        "schema_version": "approval-verification-request.v2",
        "approval_request_id": "approval-1",
        "binding": _schedule_binding(),
    }
    Draft202012Validator(SCHEMA).validate(payload)
    req = ApprovalVerificationRequest(
        approval_request_id="approval-1",
        binding=_schedule_binding(),
        authenticated_consumer_id="cap-core-approval",
    )
    assert req.canonical_authority().action_id == "ActivateSchedule"


def test_activate_schedule_v2_rejects_missing_or_wrong_action() -> None:
    bad = _schedule_binding()
    bad["authority"] = {**dict(bad["authority"]), "action_id": "DispatchLot"}  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="ActivateSchedule@v1"):
        ApprovalVerificationRequest(
            approval_request_id="approval-1",
            binding=bad,
            authenticated_consumer_id="cap-core-approval",
        )
