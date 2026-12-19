from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from automation.approval_request import (
    APPROVAL_CONTRACT,
    ScheduleApprovalBindingV1,
    ScheduleApprovalDecisionV1,
    ScheduleApprovalRequestV1,
    evaluate_schedule_approval,
    supersede_schedule_approval_request,
)

NOW = datetime(2026, 12, 19, 15, 0, tzinfo=UTC)


def binding() -> ScheduleApprovalBindingV1:
    return ScheduleApprovalBindingV1(
        proposal_id="proposal-7",
        proposal_revision="proposal-r8",
        schedule_id="schedule-4",
        schedule_revision="schedule-r9",
        world_id="world-primary",
        world_kind="PRIMARY",
        run_id="run-12",
        branch_id="branch-primary",
        source_revision="source-r15",
        source_digest="sha256:" + "a" * 64,
        validator_evidence_id="validation-3",
        validator_evidence_digest="sha256:" + "b" * 64,
        policy_revision="policy-r2",
    )


def request() -> ScheduleApprovalRequestV1:
    return ScheduleApprovalRequestV1(
        contract_version=APPROVAL_CONTRACT,
        request_id="approval-request-1",
        workflow_id="workflow-1",
        action_class="ActivateSchedule",
        requested_by="human-initiator",
        requested_at=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(minutes=10),
        required_approver_role="MANUFACTURING_OPERATIONS",
        required_approval_count=1,
        binding=binding(),
    )


def decision(**changes) -> ScheduleApprovalDecisionV1:
    values = {
        "request_id": "approval-request-1",
        "decision": "APPROVE",
        "approver_id": "human-approver",
        "authenticated": True,
        "human": True,
        "roles": frozenset({"MANUFACTURING_OPERATIONS"}),
        "decided_at": NOW - timedelta(seconds=2),
        "binding": binding(),
    }
    return ScheduleApprovalDecisionV1(**(values | changes))


def test_request_has_immutable_exact_primary_schedule_binding():
    item = request()
    assert item.well_formed()
    assert item.action_class == "ActivateSchedule"
    assert item.required_approver_role == "MANUFACTURING_OPERATIONS"
    assert item.required_approval_count == 1


def test_distinct_authenticated_human_with_exact_role_can_approve_current_request():
    assert evaluate_schedule_approval(
        request(), decision(), current_binding=binding(), now=NOW
    ).accepted


@pytest.mark.parametrize(
    ("decision_changes", "expected"),
    [
        ({"authenticated": False}, "APPROVER_AUTHORITY_INVALID"),
        ({"human": False}, "APPROVER_AUTHORITY_INVALID"),
        ({"roles": frozenset({"PLATFORM_ADMIN"})}, "APPROVER_AUTHORITY_INVALID"),
        ({"approver_id": "human-initiator"}, "SELF_APPROVAL"),
        ({"request_id": "another-request"}, "DECISION_BINDING_MISMATCH"),
        (
            {"binding": replace(binding(), world_id="other-world")},
            "DECISION_BINDING_MISMATCH",
        ),
        ({"decision": "REJECT"}, "DECISION_NOT_APPROVED"),
        ({"decided_at": NOW + timedelta(seconds=1)}, "DECISION_TIME_INVALID"),
    ],
)
def test_wrong_identity_or_decision_is_rejected(decision_changes, expected):
    result = evaluate_schedule_approval(
        request(), decision(**decision_changes), current_binding=binding(), now=NOW
    )
    assert not result.accepted
    assert result.reason == expected


@pytest.mark.parametrize(
    "changed",
    [
        {"proposal_revision": "proposal-r9"},
        {"schedule_revision": "schedule-r10"},
        {"world_id": "other-world"},
        {"run_id": "other-run"},
        {"branch_id": "other-branch"},
        {"source_revision": "source-r16"},
        {"policy_revision": "policy-r3"},
    ],
)
def test_material_binding_change_supersedes_without_editing_original(changed):
    original = request()
    current = replace(binding(), **changed)
    superseded = supersede_schedule_approval_request(
        original, current_binding=current, at=NOW
    )
    assert superseded.status == "SUPERSEDED"
    assert superseded.binding == original.binding
    assert superseded.superseded_reason is not None
    assert superseded.superseded_reason.startswith("MATERIAL_BINDING_CHANGED:")
    assert original.status == "PENDING"
    result = evaluate_schedule_approval(
        original, decision(), current_binding=current, now=NOW
    )
    assert not result.accepted and result.reason == "REQUEST_SUPERSEDED"


def test_expired_or_already_terminal_request_cannot_be_approved():
    item = request()
    expired = evaluate_schedule_approval(
        item, decision(), current_binding=binding(), now=item.expires_at
    )
    terminal = evaluate_schedule_approval(
        supersede_schedule_approval_request(
            item,
            current_binding=replace(binding(), schedule_revision="schedule-r10"),
            at=NOW,
        ),
        decision(),
        current_binding=binding(),
        now=NOW,
    )
    assert expired.reason == "REQUEST_EXPIRED"
    assert terminal.reason == "REQUEST_NOT_PENDING"
