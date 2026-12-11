from __future__ import annotations

import asyncio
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
BINDING: dict[str, object] = {
    "action_type": "ExecuteApprovedReworkDirective.v1",
    "directive_id": "directive-17",
    "directive_revision": "r4",
    "proposal_id": "proposal-31",
    "proposal_revision": "r8",
    "target_scope": {"lot_id": "lot-3", "component_id": "component-9"},
    "base_revision": "core-r22",
    "expected_revision": "core-r22",
    "world_id": "world-main",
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
        return Result(self.rows.pop(0) if self.rows else [])


def approval(
    *, binding_value: dict[str, object] = BINDING, **overrides: object
) -> dict[str, object]:
    binding = RevisionBindingSnapshot.capture(binding_value)
    value: dict[str, object] = {
        "approval_request_id": "approval-req-1",
        "approval_record_id": "approval-record-1",
        "action_class": BINDING["action_type"],
        "proposal_ref": BINDING["proposal_id"],
        "decision": "APPROVED",
        "revision_binding": {
            "canonical_json": binding.canonical_json,
            "sha256": binding.sha256,
        },
        "actor": {"principal_id": "keycloak:approver", "actor_type": "HUMAN"},
        "policy": {
            "version": binding_value["policy_version"],
            "result": "HUMAN_REQUIRED",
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
    db = FakeDatabase([[(approval(),)], []])
    result = await PostgresApprovalVerifier(db).verify(request(), now=NOW)
    assert result.approval_record_id == "approval-record-1"
    assert result.approver_id == "keycloak:approver"
    assert result.authenticated_consumer_id == "core-service"
    assert len(db.executed) == 1
    assert "INSERT" not in db.executed[0]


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
    db = FakeDatabase([[(approval(),)], []])
    with pytest.raises(ApprovalVerificationError):
        await PostgresApprovalVerifier(db).verify(
            request({**BINDING, **changes}), now=NOW
        )


@run_async
async def test_self_approval_and_expired_approval_fail_closed() -> None:
    self_binding = {**BINDING, "requested_by": "keycloak:approver"}
    with pytest.raises(ApprovalVerificationError, match="self-approval"):
        await PostgresApprovalVerifier(
            FakeDatabase([[(approval(binding_value=self_binding),)], []])
        ).verify(request(self_binding), now=NOW)
    expired = {**BINDING, "expires_at": "2026-12-11T11:59:00+00:00"}
    with pytest.raises(ApprovalVerificationError):
        await PostgresApprovalVerifier(
            FakeDatabase([[(approval(binding_value=expired),)], []])
        ).verify(request(expired), now=NOW)


@run_async
async def test_consumption_is_separate_and_same_key_retry_recovers_receipt() -> None:
    consumed_at = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    rows = [[], [(approval(),)]]
    db = FakeDatabase(rows)
    verifier = PostgresApprovalVerifier(db)
    receipt = await verifier.consume(request(), now=NOW)
    assert receipt.consumption_id
    assert "approval_consumptions" in db.executed[0]
    assert "approval_records" in db.executed[1]
    assert "INSERT INTO audit.approval_consumptions" in db.executed[2]
    retry_db = FakeDatabase(
        [
            [
                (
                    receipt.consumption_id,
                    "approval-record-1",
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
    assert retry == receipt
    assert len(retry_db.executed) == 1


@run_async
async def test_consumed_request_rejects_different_key_or_consumer() -> None:
    consumed_at = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    row = (
        "consume-1",
        "approval-record-1",
        BINDING["idempotency_key"],
        RevisionBindingSnapshot.capture(BINDING).sha256,
        "another-service",
        consumed_at,
    )
    with pytest.raises(ApprovalConsumptionConflict):
        await PostgresApprovalVerifier(FakeDatabase([[row]])).consume(
            request(), now=NOW
        )
