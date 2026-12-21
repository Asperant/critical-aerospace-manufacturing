# pyright: reportMissingTypeStubs=false

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from functools import wraps
from typing import Any

import pytest
from cap_approval_audit import (
    ApprovalRequestSnapshot,
    PostgresApprovalRequestStore,
    RequestConflict,
    RequestInsertResult,
)


class Cursor:
    def __init__(self, row: tuple[object, ...] | None) -> None:
        self.row = row

    async def fetchone(self) -> tuple[object, ...] | None:
        return self.row


class Database:
    def __init__(self, rows: list[tuple[object, ...] | None]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    async def execute(self, query: str, params: Sequence[object]):
        self.calls.append((query, tuple(params)))
        return Cursor(self.rows.pop(0))


NOW = datetime.now(UTC)


def run_async(function: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(function)
    def wrapped(*args: object, **kwargs: object) -> Any:
        return asyncio.run(function(*args, **kwargs))

    return wrapped


def request(*, request_id: str = "request-1") -> ApprovalRequestSnapshot:
    return ApprovalRequestSnapshot.build(
        approval_request_id=request_id,
        requester_id="automation-approval",
        actor_assertion_jti="assertion-request-1",
        idempotency_key="submission-key",
        binding={
            "action_type": "ExecuteApprovedReworkDirective.v1",
            "proposal": "proposal-1",
            "proposal_revision": "proposal-r3",
            "target": "component-7",
            "target_revision": "core-r8",
            "world_id": "primary",
            "run_id": "run-3",
            "branch_id": "main",
        },
        presentation={"summary": "Synthetic unit fixture"},
        created_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )


@run_async
async def test_request_insert_is_idempotent_for_same_request_digest() -> None:
    item = request()
    db = Database([(item.approval_request_id, item.request_sha256)])
    result = await PostgresApprovalRequestStore(db).create(item)
    assert result is RequestInsertResult.INSERTED
    assert db.calls[0][0].lstrip().startswith("INSERT INTO audit.approval_requests")
    assert db.calls[0][1][4] == item.binding_json
    assert db.calls[0][1][6] == item.binding_sha256


@run_async
async def test_request_key_replay_returns_original_only_for_same_content() -> None:
    item = request()
    db = Database(
        [
            None,
            (
                item.approval_request_id,
                "automation-approval",
                "assertion-request-1",
                "submission-key",
                item.request_sha256,
            ),
            None,
        ]
    )
    assert (
        await PostgresApprovalRequestStore(db).create(item)
        is RequestInsertResult.ALREADY_RECORDED
    )
    assert (
        await PostgresApprovalRequestStore(
            Database(
                [
                    None,
                    (
                        item.approval_request_id,
                        "automation-approval",
                        "assertion-request-1",
                        "submission-key",
                        item.request_sha256,
                    ),
                    None,
                ]
            )
        ).create(request(request_id="retry-generated-id"))
        is RequestInsertResult.ALREADY_RECORDED
    )
    conflict_db = Database(
        [
            None,
            (
                item.approval_request_id,
                "automation-approval",
                "assertion-request-1",
                "submission-key",
                "f" * 64,
            ),
            None,
        ]
    )
    with pytest.raises(RequestConflict, match="conflicts"):
        await PostgresApprovalRequestStore(conflict_db).create(item)


@run_async
async def test_decision_claim_binds_key_payload_and_actor_assertion_jti() -> None:
    db = Database([("approval-record-1",)])
    result = await PostgresApprovalRequestStore(db).record_decision_key(
        approval_request_id="request-1",
        approver_id="keycloak:approver-1",
        idempotency_key="decision-1",
        payload_sha256="a" * 64,
        actor_assertion_jti="00000000-0000-4000-8000-000000000001",
        approval_record_id="approval-record-1",
        recorded_at=NOW,
    )
    assert result is RequestInsertResult.INSERTED
    assert (
        db.calls[0][0]
        .lstrip()
        .startswith("INSERT INTO audit.approval_decision_idempotency")
    )
    assert db.calls[0][1][4] == "00000000-0000-4000-8000-000000000001"


@run_async
async def test_replayed_assertion_jti_under_another_key_fails_closed() -> None:
    db = Database([None, None, ("a" * 64, "some-other-jti", "approval-record-1")])
    with pytest.raises(RequestConflict, match="jti"):
        await PostgresApprovalRequestStore(db).record_decision_key(
            approval_request_id="request-1",
            approver_id="keycloak:approver-1",
            idempotency_key="decision-2",
            payload_sha256="a" * 64,
            actor_assertion_jti="00000000-0000-4000-8000-000000000001",
            approval_record_id="approval-record-2",
            recorded_at=NOW,
        )


def test_request_expiry_and_canonical_json_are_validated() -> None:
    with pytest.raises(ValueError, match="expiry"):
        ApprovalRequestSnapshot.build(
            approval_request_id="request-1",
            requester_id="automation-approval",
            actor_assertion_jti="assertion-invalid",
            idempotency_key="key",
            binding={"world_id": "primary"},
            presentation={},
            created_at=NOW,
            expires_at=NOW,
        )
    with pytest.raises(ValueError, match="canonical JSON"):
        ApprovalRequestSnapshot.build(
            approval_request_id="request-1",
            requester_id="automation-approval",
            actor_assertion_jti="assertion-invalid",
            idempotency_key="key",
            binding={"not-json": object()},
            presentation={},
            created_at=NOW,
            expires_at=NOW + timedelta(minutes=1),
        )
