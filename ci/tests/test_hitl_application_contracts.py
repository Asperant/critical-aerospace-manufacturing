from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest
from jsonschema import Draft202012Validator, ValidationError

CONTRACTS = (
    Path(__file__).resolve().parents[2] / "packages" / "approval-audit" / "contracts"
)


def schema(relative: str) -> dict[str, Any]:
    value = json.loads((CONTRACTS / relative).read_text(encoding="utf-8"))
    cast(Any, Draft202012Validator).check_schema(value)
    return value


def validate(schema_value: dict[str, Any], instance: object) -> None:
    cast(Any, Draft202012Validator(schema_value)).validate(instance)


def binding() -> dict[str, object]:
    return {
        "action_type": "ExecuteApprovedReworkDirective.v1",
        "directive_id": "directive-1",
        "directive_revision": "rev-1",
        "action_proposal_id": "proposal-1",
        "proposal_revision": "sha256:" + "a" * 64,
        "recovery_plan_id": "plan-1",
        "recovery_plan_content_digest": "b" * 64,
        "schedule_candidate_id": None,
        "target": "component-1",
        "target_revision": "component-rev-4",
        "target_scope": {
            "target_id": "component-1",
            "lot_id": "lot-1",
            "component_id": "component-1",
        },
        "world_id": "PRIMARY",
        "run_id": "run-1",
        "branch_id": "main",
        "base_revision": "core-rev-4",
        "expected_revision": "core-rev-4",
        "decision_context_version": "decision-context-v1",
        "authority": {
            "risk_class": "R2",
            "policy_id": "rework-policy",
            "policy_version": "policy-v1",
            "action_id": "ExecuteApprovedReworkDirective",
            "action_version": 1,
            "variant": None,
            "authority_level": "L2",
            "decision": "HUMAN_REQUIRED",
            "reason_code": "QUALITY_REWORK",
            "hard_human_required": True,
            "dual_approval_required": False,
            "required_approver_roles": ["quality-engineer"],
            "required_approval_count": 1,
        },
        "policy_version": "policy-v1",
        "expires_at": "2026-12-22T00:00:00Z",
        "idempotency_key": "execute-1",
        "route_visit_id": "visit-1",
        "operation_id": "operation-1",
    }


def presentation() -> dict[str, object]:
    return {
        "summary": "Review rework proposal",
        "reason": "A human decision is required.",
        "evidence_refs": ["evidence-1"],
        "counter_evidence_refs": [],
        "alternatives": ["hold"],
        "unknowns": ["inspection pending"],
        "risk_summary": "Manual rework risk",
        "reversibility": "COMPENSATABLE",
    }


def test_approval_create_and_response_schemas_bind_world_run_branch_and_policy() -> (
    None
):
    create = {
        "schema_version": "approval-request-create.v1",
        "idempotency_key": "request-1",
        "binding": binding(),
        "presentation": presentation(),
    }
    validate(schema("v1/approval-request-create.v1.schema.json"), create)

    response = {
        "schema_version": "approval-request.v1",
        "approval_request_id": "approval-1",
        "request_revision": 1,
        "requester_id": "automation-worker",
        "created_at": "2026-12-21T12:00:00Z",
        "status": "PENDING",
        "idempotency_key": "request-1",
        "binding": {**binding(), "requested_by": "human:requester-1"},
        "presentation": presentation(),
        "binding_sha256": "c" * 64,
        "decisions": cast(list[object], []),
    }
    validate(schema("v1/approval-request.v1.schema.json"), response)


def test_caller_cannot_supply_requester_or_decision_identity() -> None:
    create = {
        "schema_version": "approval-request-create.v1",
        "idempotency_key": "request-1",
        "binding": binding(),
        "presentation": presentation(),
        "requester_id": "forged-human",
    }
    with pytest.raises(ValidationError):
        validate(schema("v1/approval-request-create.v1.schema.json"), create)

    decision = {
        "schema_version": "approval-decision-submit.v1",
        "request_revision": 1,
        "binding_sha256": "c" * 64,
        "decision": "APPROVED",
        "reason": "Reviewed evidence.",
        "idempotency_key": "decision-1",
        "approver_id": "forged-human",
        "approver_role": "manufacturing-operations",
    }
    with pytest.raises(ValidationError):
        validate(schema("v1/approval-decision-submit.v1.schema.json"), decision)


def test_verification_v2_requires_world_run_and_branch_without_consumer_claim() -> None:
    request = {
        "schema_version": "approval-verification-request.v2",
        "approval_request_id": "approval-1",
        "binding": {**binding(), "requested_by": "human:requester-1"},
    }
    validate(schema("v2/approval-verification-request.v2.schema.json"), request)
    request["binding"] = {
        k: v
        for k, v in {**binding(), "requested_by": "human:requester-1"}.items()
        if k != "branch_id"
    }
    with pytest.raises(ValidationError):
        validate(schema("v2/approval-verification-request.v2.schema.json"), request)
