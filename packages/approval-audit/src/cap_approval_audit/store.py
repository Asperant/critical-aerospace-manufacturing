"""Append-only PostgreSQL storage for ApprovalRecord values."""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from typing import Protocol

from cap_approval_audit.records import ApprovalRecord


class AsyncPostgresCursor(Protocol):
    """Small psycopg AsyncCursor-compatible result surface."""

    async def fetchone(self) -> Sequence[object] | None: ...


class AsyncPostgresConnection(Protocol):
    """Small psycopg AsyncConnection-compatible surface."""

    async def execute(
        self, query: str, params: Sequence[object]
    ) -> AsyncPostgresCursor: ...


class AppendResult(StrEnum):
    INSERTED = "INSERTED"
    ALREADY_RECORDED = "ALREADY_RECORDED"


class ApprovalRecordConflict(RuntimeError):
    """An existing record ID was presented with different immutable contents."""


_INSERT = """
INSERT INTO audit.approval_records (
    approval_record_id, schema_version, approval_request_id, action_class,
    subject_kind, subject_id, actor_id, actor_type, actor_role, authority_level,
    decision, decision_reason, policy_ref, policy_version, policy_result,
    proposal_ref, plan_ref, plan_sha256, command_ref, command_version,
    command_sha256, effect_ref, verification_ref, action_outcome, world_id,
    environment_id, revision_binding_sha256, proposed_at, recorded_at,
    executed_at, effect_at, verified_at, record_json, record_sha256
)
VALUES (
    %s, 'approval-record.v1', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
    %s, %s, %s, %s, %s::jsonb, %s
)
ON CONFLICT (approval_record_id) DO NOTHING
RETURNING approval_record_id
"""

_EXISTING_DIGEST = """
SELECT record_sha256
FROM audit.approval_records
WHERE approval_record_id = %s
"""


class PostgresApprovalRecordStore:
    """Append one record; the owning application controls commit boundaries."""

    def __init__(self, connection: AsyncPostgresConnection) -> None:
        self._connection = connection

    async def append(self, record: ApprovalRecord) -> AppendResult:
        inserted = await self._connection.execute(
            _INSERT,
            (
                record.approval_record_id,
                record.approval_request_id,
                record.action_class,
                record.subject.kind,
                record.subject.subject_id,
                record.actor.principal_id,
                record.actor.actor_type.value,
                record.actor.role,
                record.actor.authority_level,
                record.decision.value,
                record.decision_reason,
                record.policy_ref,
                record.policy_version,
                record.policy_result,
                record.proposal_ref,
                record.plan_ref,
                record.plan_sha256,
                record.command_ref,
                record.command_version,
                record.command_sha256,
                record.effect_ref,
                record.verification_ref,
                record.action_outcome.value,
                record.world_id,
                record.environment_id,
                record.revision_binding.sha256,
                record.proposed_at,
                record.decided_at,
                record.executed_at,
                record.effect_at,
                record.verified_at,
                record.canonical_json(),
                record.sha256,
            ),
        )
        inserted_row = await inserted.fetchone()
        if inserted_row is not None:
            if not inserted_row or inserted_row[0] != record.approval_record_id:
                raise RuntimeError("inserted approval record ID did not match request")
            return AppendResult.INSERTED

        existing = await self._connection.execute(
            _EXISTING_DIGEST, (record.approval_record_id,)
        )
        row = await existing.fetchone()
        if row is None or not row:
            raise RuntimeError("approval record conflict could not be read back")
        if row[0] != record.sha256:
            raise ApprovalRecordConflict(
                "record ID already exists with different immutable contents"
            )
        return AppendResult.ALREADY_RECORDED
