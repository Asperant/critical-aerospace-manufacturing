# pyright: reportMissingTypeStubs=false

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest
from cap_approval_audit import (
    ApprovalApplicationError,
    ApprovalDecision,
    CreateApprovalRequest,
    SubmitApprovalDecision,
    build_decision_record,
    create_approval_snapshot,
)
from cap_approval_audit.records import RevisionBindingSnapshot

NOW = datetime.now(UTC)


def binding() -> dict[str, object]:
    return {
        "action_type": "ExecuteApprovedReworkDirective.v1",
        "directive_id": "directive-1",
        "directive_revision": "directive-r2",
        "action_proposal_id": "proposal-1",
        "proposal_revision": "proposal-r7",
        "recovery_plan_id": "plan-1",
        "recovery_plan_content_digest": "sha256:" + "a" * 64,
        "schedule_candidate_id": None,
        "target": "component-1",
        "target_revision": "core-r8",
        "target_scope": {
            "target_id": "component-1",
            "lot_id": "lot-1",
            "component_id": "component-1",
        },
        "world_id": "world-1",
        "run_id": "run-1",
        "branch_id": "main",
        "base_revision": "core-r8",
        "expected_revision": "core-r8",
        "decision_context_version": "context-r4",
        "authority": {
            "risk_class": "R2",
            "policy_id": "rework-policy",
            "policy_version": "policy-3",
            "action_id": "ExecuteApprovedReworkDirective",
            "action_version": 1,
            "variant": "REWORK_EXECUTION",
            "authority_level": "L2",
            "decision": "HUMAN_REQUIRED",
            "reason_code": "HITL_REQUIRED",
            "hard_human_required": True,
            "dual_approval_required": False,
            "required_approver_roles": ["QUALITY_MANAGER"],
            "required_approval_count": 1,
        },
        "policy_version": "policy-3",
        "expires_at": (NOW + timedelta(minutes=5)).isoformat(),
        "idempotency_key": "command-1",
        "route_visit_id": "visit-1",
        "operation_id": "op-1",
    }


@dataclass(frozen=True)
class HumanActor:
    subject: str = "keycloak:approver"
    roles: frozenset[str] = frozenset({"QUALITY_MANAGER"})
    world_id: str = "world-1"
    run_id: str = "run-1"
    branch_id: str = "main"


def saved_request() -> dict[str, object]:
    result = create_approval_snapshot(
        CreateApprovalRequest("submit-1", binding(), {"summary": "Bound proposal"}),
        authenticated_requester_id="keycloak:requester",
        actor_assertion_jti="request-assertion-1",
        request_id="approval-1",
        now=NOW,
    )
    return {
        "approval_request_id": result.approval_request_id,
        "requester_id": result.requester_id,
        "binding": json.loads(result.binding_json),
        "created_at": result.created_at,
    }


def command(request: dict[str, object]) -> SubmitApprovalDecision:
    return SubmitApprovalDecision(
        request_revision=1,
        binding_sha256=RevisionBindingSnapshot.capture(
            cast(Mapping[str, object], request["binding"])
        ).sha256,
        policy_version="policy-3",
        decision=ApprovalDecision.APPROVED,
        reason="Reviewed exact proposal and evidence.",
        idempotency_key="decision-1",
    )


def test_create_derives_identity_and_approval_record_preserves_exact_binding() -> None:
    request = saved_request()
    record = build_decision_record(request, command(request), HumanActor(), now=NOW)
    assert record.actor.principal_id == "keycloak:approver"
    assert record.actor.actor_type.value == "HUMAN"
    assert record.actor.role == "QUALITY_MANAGER"
    assert record.subject.subject_id == "component-1"
    assert record.revision_binding.as_object() == request["binding"]
    assert record.action_outcome.value == "NOT_EXECUTED"
    assert record.command_ref is None


def test_request_cannot_supply_requester_identity_and_human_self_approval_fails() -> (
    None
):
    malformed = binding()
    malformed["requested_by"] = "forged-user"
    with pytest.raises(ApprovalApplicationError, match="cannot supply"):
        create_approval_snapshot(
            CreateApprovalRequest("submit-1", malformed, {"summary": "x"}),
            authenticated_requester_id="automation-approval",
            actor_assertion_jti="request-assertion-2",
            request_id="approval-1",
            now=NOW,
        )
    request = saved_request()
    with pytest.raises(ApprovalApplicationError, match="self-approval"):
        build_decision_record(
            request,
            command(request),
            HumanActor(subject="keycloak:requester"),
            now=NOW,
        )


@pytest.mark.parametrize(
    "actor",
    [
        HumanActor(roles=frozenset({"VIEWER"})),
        HumanActor(world_id="other-world"),
        HumanActor(run_id="other-run"),
        HumanActor(branch_id="other-branch"),
    ],
)
def test_wrong_role_or_world_run_branch_fails_closed(actor: HumanActor) -> None:
    request = saved_request()
    with pytest.raises(ApprovalApplicationError):
        build_decision_record(request, command(request), actor, now=NOW)


def test_stale_binding_revision_expiry_and_blank_reason_fail_closed() -> None:
    request = saved_request()
    with pytest.raises(ApprovalApplicationError, match="stale"):
        build_decision_record(
            request,
            SubmitApprovalDecision(
                2,
                command(request).binding_sha256,
                "policy-3",
                ApprovalDecision.APPROVED,
                "ok",
                "decision-2",
            ),
            HumanActor(),
            now=NOW,
        )
    with pytest.raises(ApprovalApplicationError, match="expired"):
        build_decision_record(
            request,
            command(request),
            HumanActor(),
            now=NOW + timedelta(minutes=6),
        )
    with pytest.raises(ApprovalApplicationError, match="reason"):
        build_decision_record(
            request,
            SubmitApprovalDecision(
                1,
                command(request).binding_sha256,
                "policy-3",
                ApprovalDecision.APPROVED,
                " ",
                "decision-3",
            ),
            HumanActor(),
            now=NOW,
        )


def test_policy_version_is_not_a_request_revision_or_binding_digest() -> None:
    request = saved_request()
    command_value = command(request)
    assert command_value.request_revision == 1
    assert command_value.binding_sha256 != command_value.policy_version
    with pytest.raises(ApprovalApplicationError, match="policy version is stale"):
        build_decision_record(
            request,
            SubmitApprovalDecision(
                command_value.request_revision,
                command_value.binding_sha256,
                "policy-2",
                command_value.decision,
                command_value.reason,
                command_value.idempotency_key,
            ),
            HumanActor(),
            now=NOW,
        )
