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

    missing_policy_version = {
        "schema_version": "approval-decision-command.v1",
        "request_revision": 1,
        "binding_sha256": "c" * 64,
        "decision": "APPROVED",
        "reason": "Reviewed evidence.",
        "idempotency_key": "decision-1",
    }
    with pytest.raises(ValidationError):
        validate(
            schema("v1/approval-decision-command.v1.schema.json"),
            missing_policy_version,
        )

    exact_policy_binding = {**missing_policy_version, "policy_version": "policy-v1"}
    validate(
        schema("v1/approval-decision-command.v1.schema.json"), exact_policy_binding
    )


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


def test_approval_listing_requires_signed_scope_and_bounds_pagination() -> None:
    query_schema = schema("v1/approval-requests-query.v1.schema.json")
    query = {
        "world_id": "PRIMARY",
        "run_id": "run-1",
        "branch_id": "main",
        "status": "PENDING",
        "limit": 50,
        "cursor": None,
    }
    validate(query_schema, query)
    with pytest.raises(ValidationError):
        validate(query_schema, {**query, "limit": 101})
    with pytest.raises(ValidationError):
        validate(query_schema, {**query, "actor_id": "browser-controlled"})

    summary_binding = {
        key: value
        for key, value in binding().items()
        if key
        in {
            "action_proposal_id",
            "proposal_revision",
            "recovery_plan_id",
            "recovery_plan_content_digest",
            "schedule_candidate_id",
            "target",
            "target_revision",
            "target_scope",
            "world_id",
            "run_id",
            "branch_id",
            "base_revision",
            "expected_revision",
            "decision_context_version",
            "policy_version",
            "authority",
        }
    }
    page = {
        "schema_version": "approval-requests-page.v1",
        "actor_id": "keycloak:approver",
        "scope": {"world_id": "PRIMARY", "run_id": "run-1", "branch_id": "main"},
        "status_filter": "PENDING",
        "items": [
            {
                "approval_request_id": "approval-1",
                "request_revision": 1,
                "requester_id": "keycloak:requester",
                "created_at": "2026-12-21T12:00:00Z",
                "expires_at": "2026-12-21T13:00:00Z",
                "status": "PENDING",
                "binding_sha256": "c" * 64,
                "binding": summary_binding,
            }
        ],
        "page": {"limit": 50, "next_cursor": None},
        "generated_at": "2026-12-21T12:00:00Z",
        "correlation_id": "correlation-1",
    }
    validate(schema("v1/approval-requests-page.v1.schema.json"), page)
