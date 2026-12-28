from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from functools import wraps

import pytest
from cap_approval_audit import (
    ApprovalConsumptionConflict,
    ApprovalVerificationError,
    ApprovalVerificationRequest,
    PostgresApprovalVerifier,
    RevisionBindingSnapshot,
)

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
AUTHORITY: dict[str, object] = {
    "risk_class": "R2",
    "policy_id": "rework-policy",
    "policy_version": "policy-5",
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
}
BINDING: dict[str, object] = {
    "action_type": "ExecuteApprovedReworkDirective.v1",
    "directive_id": "directive-17",
    "directive_revision": "r4",
    "action_proposal_id": "proposal-31",
    "proposal_revision": "r8",
    "recovery_plan_id": "plan-7",
    "recovery_plan_content_digest": "sha256:" + "a" * 64,
    "schedule_candidate_id": "candidate-2",
    "target": "lot-3",
    "target_revision": "core-r22",
    "world_id": "world-main",
    "run_id": "fixture-run",
    "branch_id": "fixture-branch",
    "base_revision": "core-r22",
    "decision_context_version": "context-9",
    "authority": AUTHORITY,
    "target_scope": {
        "target_id": "lot-3",
        "lot_id": "lot-3",
        "component_id": "component-9",
    },
    "expected_revision": "core-r22",
    "policy_version": "policy-5",
    "expires_at": "2026-12-11T12:05:00+00:00",
    "idempotency_key": "rework-command-55",
    "route_visit_id": "visit-2",
    "operation_id": "op-rework-1",
    "requested_by": "keycloak:requester",
}


def run_async(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        asyncio.run(function(*args, **kwargs))

    return wrapper


class Result:
    def __init__(self, rows: list[Sequence[object]]) -> None:
        self.rows = rows

    async def fetchone(self) -> Sequence[object] | None:
        return self.rows.pop(0) if self.rows else None


class FakeDatabase:
    def __init__(self, rows: list[list[Sequence[object]]]) -> None:
        self.rows = rows
        self.executed: list[str] = []

    async def execute(self, query: str, params: Sequence[object]) -> Result:
        self.executed.append(query)
        if "INSERT INTO audit.approval_consumptions" in query:
            return Result([(params[0], params[-1])])
        rows = self.rows.pop(0) if self.rows else []
        if "SELECT record_json, record_sha256" in query:
            rows = [
                row
                if len(row) == 2
                else (
                    row[0],
                    hashlib.sha256(
                        json.dumps(
                            row[0],
                            ensure_ascii=False,
                            allow_nan=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ).encode("utf-8")
                    ).hexdigest(),
                )
                for row in rows
            ]
        return Result(rows)


def approval(
    *,
    binding_value: dict[str, object] = BINDING,
    actor_id: str = "keycloak:approver",
    actor_role: str = "QUALITY_MANAGER",
    **overrides: object,
) -> dict[str, object]:
    binding = RevisionBindingSnapshot.capture(binding_value)
    value: dict[str, object] = {
        "approval_request_id": "approval-req-1",
        "approval_record_id": "approval-record-1",
        "action_class": BINDING["action_type"],
        "proposal_ref": BINDING["action_proposal_id"],
        "plan_ref": BINDING["recovery_plan_id"],
        "plan_sha256": "a" * 64,
        "decision": "APPROVED",
        "revision_binding": {
            "canonical_json": binding.canonical_json,
            "sha256": binding.sha256,
        },
        "actor": {
            "principal_id": actor_id,
            "actor_type": "HUMAN",
            "role": actor_role,
        },
        "policy": {
            "version": binding_value["policy_version"],
            "result": binding_value["authority"]["decision"],
        },
        "world_id": binding_value["world_id"],
        "action_outcome": "NOT_EXECUTED",
        "timestamps": {"decided_at": "2026-12-11T11:55:00+00:00"},
    }
    value.update(overrides)
    return value


def request(
    binding: dict[str, object] = BINDING, consumer: str = "core-service"
) -> ApprovalVerificationRequest:
    return ApprovalVerificationRequest("approval-req-1", binding, consumer)


def test_base_revision_must_match_expected_revision() -> None:
    with pytest.raises(ValueError, match="base_revision"):
        request({**BINDING, "base_revision": "core-r21"})


@run_async
async def test_exact_approval_verifies_read_only_and_carries_bound_identity() -> None:
    db = FakeDatabase([[], [(approval(),)], []])
    result = await PostgresApprovalVerifier(db).verify(request(), now=NOW)
    assert result.approval_record_ids == ("approval-record-1",)
    assert result.approver_ids == ("keycloak:approver",)
    assert result.requester_id == "keycloak:requester"
    assert result.approver_roles == ("QUALITY_MANAGER",)
    assert result.authenticated_consumer_id == "core-service"
    assert len(db.executed) == 2 and all("INSERT" not in query for query in db.executed)


@run_async
@pytest.mark.parametrize(
    "changes",
    [
        {"directive_revision": "r5"},
        {"route_visit_id": "visit-other"},
        {"idempotency_key": "key-other"},
        {"world_id": "world-other"},
    ],
)
async def test_binding_mismatch_fails_closed(changes: dict[str, str]) -> None:
    with pytest.raises(ApprovalVerificationError):
        await PostgresApprovalVerifier(FakeDatabase([[], [(approval(),)], []])).verify(
            request({**BINDING, **changes}), now=NOW
        )


@run_async
async def test_self_approval_expiry_and_wrong_role_fail_closed() -> None:
    self_binding = {**BINDING, "requested_by": "keycloak:approver"}
    with pytest.raises(ApprovalVerificationError, match="self-approval"):
        await PostgresApprovalVerifier(
            FakeDatabase([[], [(approval(binding_value=self_binding),)], []])
        ).verify(request(self_binding), now=NOW)
    expired = {**BINDING, "expires_at": "2026-12-11T11:59:00+00:00"}
    with pytest.raises(ApprovalVerificationError, match="expired"):
        await PostgresApprovalVerifier(FakeDatabase([[], []])).verify(
            request(expired), now=NOW
        )
    wrong_role = approval(
        actor={
            "principal_id": "keycloak:approver",
            "actor_type": "HUMAN",
            "role": "OPERATOR",
        }
    )
    with pytest.raises(ApprovalVerificationError, match="quorum"):
        await PostgresApprovalVerifier(FakeDatabase([[], [(wrong_role,)], []])).verify(
            request(), now=NOW
        )


@run_async
async def test_tampered_audit_record_digest_fails_closed() -> None:
    with pytest.raises(ApprovalVerificationError, match="digest"):
        await PostgresApprovalVerifier(
            FakeDatabase([[], [(approval(), "0" * 64)], []])
        ).verify(request(), now=NOW)


@run_async
async def test_distinct_approver_quorum_is_enforced() -> None:
    authority = {
        **AUTHORITY,
        "decision": "DUAL_APPROVAL_REQUIRED",
        "dual_approval_required": True,
        "required_approver_roles": ["QUALITY_MANAGER", "SAFETY_MANAGER"],
        "required_approval_count": 2,
    }
    binding = {**BINDING, "authority": authority}
    one = approval(binding_value=binding)
    with pytest.raises(ApprovalVerificationError, match="quorum"):
        await PostgresApprovalVerifier(FakeDatabase([[], [(one,)], []])).verify(
            request(binding), now=NOW
        )
    second = approval(
        binding_value=binding,
        actor_id="keycloak:approver-2",
        actor_role="SAFETY_MANAGER",
        approval_record_id="approval-record-2",
    )
    db = FakeDatabase([[], [(one,), (second,)], []])
    result = await PostgresApprovalVerifier(db).verify(request(binding), now=NOW)
    assert result.approver_ids == ("keycloak:approver", "keycloak:approver-2")
    assert result.approver_roles == ("QUALITY_MANAGER", "SAFETY_MANAGER")

    same_role = approval(
        binding_value=binding,
        actor_id="keycloak:approver-2",
        actor_role="QUALITY_MANAGER",
        approval_record_id="approval-record-2",
    )
    with pytest.raises(ApprovalVerificationError, match="distinct required roles"):
        await PostgresApprovalVerifier(
            FakeDatabase([[], [(one,), (same_role,)], []])
        ).verify(request(binding), now=NOW)


@run_async
async def test_consumption_is_separate_and_same_key_retry_recovers_receipt() -> None:
    consumed_at = NOW
    db = FakeDatabase([[], [], [(approval(),)], []])
    verifier = PostgresApprovalVerifier(db)
    receipt = await verifier.consume(request(), now=NOW)
    assert receipt.approval_record_ids == ("approval-record-1",)
    assert (
        "approval_consumptions" in db.executed[0]
        and "approval_records" in db.executed[2]
    )
    assert "INSERT INTO audit.approval_consumptions" in db.executed[3]
    retry_db = FakeDatabase(
        [
            [
                (
                    receipt.consumption_id,
                    ["approval-record-1"],
                    BINDING["idempotency_key"],
                    RevisionBindingSnapshot.capture(BINDING).sha256,
                    "core-service",
                    consumed_at,
                )
            ]
        ]
    )
    retry = await PostgresApprovalVerifier(retry_db).consume(
        request(), now=datetime(2026, 12, 12, tzinfo=UTC)
    )
    assert retry == receipt and len(retry_db.executed) == 1


@run_async
async def test_consumed_request_rejects_different_key_or_consumer() -> None:
    row = (
        "consume-1",
        ["approval-record-1"],
        BINDING["idempotency_key"],
        RevisionBindingSnapshot.capture(BINDING).sha256,
        "another-service",
        NOW,
    )
    with pytest.raises(ApprovalConsumptionConflict):
        await PostgresApprovalVerifier(FakeDatabase([[row]])).consume(
            request(), now=NOW
        )
