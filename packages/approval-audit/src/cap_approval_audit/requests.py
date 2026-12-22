"""Immutable approval-request persistence and atomic decision replay keys.

The caller owns the PostgreSQL transaction. A request insert, the decision key
insert, and the existing append-only ApprovalRecord insert can therefore share
one transaction without making a consumption receipt imply Core execution.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol


class RequestConflict(RuntimeError):
    """An idempotency key or assertion JTI was reused with different content."""


class RequestInsertResult(StrEnum):
    INSERTED = "INSERTED"
    ALREADY_RECORDED = "ALREADY_RECORDED"


class RequestCursor(Protocol):
    async def fetchone(self) -> Sequence[object] | None: ...


class RequestDatabase(Protocol):
    async def execute(self, query: str, params: Sequence[object]) -> RequestCursor: ...


def _canonical(value: Mapping[str, object]) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as error:
        raise ValueError("request data must be canonical JSON") from error


@dataclass(frozen=True, slots=True)
class ApprovalRequestSnapshot:
    approval_request_id: str
    requester_id: str
    actor_assertion_jti: str
    idempotency_key: str
    binding_json: str
    presentation_json: str
    binding_sha256: str
    request_sha256: str
    created_at: datetime
    expires_at: datetime

    @classmethod
    def build(
        cls,
        *,
        approval_request_id: str,
        requester_id: str,
        actor_assertion_jti: str,
        idempotency_key: str,
        binding: Mapping[str, object],
        presentation: Mapping[str, object],
        created_at: datetime,
        expires_at: datetime,
    ) -> ApprovalRequestSnapshot:
        if not all(
            (
                approval_request_id.strip(),
                requester_id.strip(),
                actor_assertion_jti.strip(),
                idempotency_key.strip(),
            )
        ):
            raise ValueError(
                "request identity, authenticated requester and idempotency are required"
            )
        if (
            created_at.tzinfo is None
            or created_at.utcoffset() is None
            or expires_at.tzinfo is None
            or expires_at.utcoffset() is None
            or expires_at <= created_at
        ):
            raise ValueError(
                "request timestamps must be aware and expiry must follow creation"
            )
        binding_json = _canonical(binding)
        presentation_json = _canonical(presentation)
        binding_sha256 = hashlib.sha256(binding_json.encode("utf-8")).hexdigest()
        request_json = _canonical(
            {
                "requester_id": requester_id,
                "binding": json.loads(binding_json),
                "presentation": json.loads(presentation_json),
            }
        )
        return cls(
            approval_request_id,
            requester_id,
            actor_assertion_jti,
            idempotency_key,
            binding_json,
            presentation_json,
            binding_sha256,
            hashlib.sha256(request_json.encode("utf-8")).hexdigest(),
            created_at,
            expires_at,
        )


_INSERT_REQUEST = """
INSERT INTO audit.approval_requests (
    approval_request_id, requester_id, actor_assertion_jti, idempotency_key, binding_json,
    presentation_json, binding_sha256, request_sha256, created_at, expires_at
)
VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s)
ON CONFLICT DO NOTHING
RETURNING approval_request_id, request_sha256
"""
_REQUEST_BY_IDEMPOTENCY = """
SELECT approval_request_id, requester_id, actor_assertion_jti, idempotency_key, request_sha256
FROM audit.approval_requests
WHERE requester_id = %s AND idempotency_key = %s
"""
_REQUEST_BY_JTI = """
SELECT approval_request_id, requester_id, actor_assertion_jti, idempotency_key, request_sha256
FROM audit.approval_requests WHERE actor_assertion_jti = %s
"""
_GET_REQUEST = """
SELECT approval_request_id, requester_id, actor_assertion_jti, idempotency_key, binding_json,
       presentation_json, binding_sha256, request_sha256, created_at, expires_at
FROM audit.approval_requests WHERE approval_request_id = %s
"""
_GET_REQUEST_BY_IDEMPOTENCY = """
SELECT approval_request_id, requester_id, actor_assertion_jti, idempotency_key, binding_json,
       presentation_json, binding_sha256, request_sha256, created_at, expires_at
FROM audit.approval_requests
WHERE requester_id = %s AND idempotency_key = %s
"""
_LIST_VISIBLE_REQUESTS = """
SELECT approval_request_id, requester_id, actor_assertion_jti, idempotency_key,
       binding_json, presentation_json, binding_sha256, request_sha256,
       created_at, expires_at
FROM audit.approval_requests
WHERE binding_json->>'world_id' = %s
  AND binding_json->>'run_id' = %s
  AND binding_json->>'branch_id' = %s
  AND (
      requester_id = %s
      OR EXISTS (
          SELECT 1
          FROM jsonb_array_elements_text(
              COALESCE(binding_json #> '{authority,required_approver_roles}', '[]'::jsonb)
          ) AS required(role)
          WHERE required.role = ANY(%s::text[])
      )
  )
  AND (
      %s::timestamptz IS NULL
      OR (created_at, approval_request_id) < (%s::timestamptz, %s::text)
  )
ORDER BY created_at DESC, approval_request_id DESC
LIMIT %s
"""
_INSERT_DECISION_KEY = """
INSERT INTO audit.approval_decision_idempotency (
    approval_request_id, approver_id, idempotency_key, payload_sha256,
    actor_assertion_jti, approval_record_id, recorded_at
)
VALUES (%s, %s, %s, %s, %s, %s, %s)
ON CONFLICT DO NOTHING
RETURNING approval_record_id
"""
_DECISION_BY_IDEMPOTENCY = """
SELECT payload_sha256, actor_assertion_jti, approval_record_id
FROM audit.approval_decision_idempotency
WHERE approval_request_id = %s AND approver_id = %s AND idempotency_key = %s
"""
_DECISION_BY_JTI = """
SELECT payload_sha256, actor_assertion_jti, approval_record_id
FROM audit.approval_decision_idempotency WHERE actor_assertion_jti = %s
"""


class PostgresApprovalRequestStore:
    """Persist request snapshots and replay keys without owning commit timing."""

    def __init__(self, database: RequestDatabase) -> None:
        self._database = database

    async def create(self, request: ApprovalRequestSnapshot) -> RequestInsertResult:
        cursor = await self._database.execute(
            _INSERT_REQUEST,
            (
                request.approval_request_id,
                request.requester_id,
                request.actor_assertion_jti,
                request.idempotency_key,
                request.binding_json,
                request.presentation_json,
                request.binding_sha256,
                request.request_sha256,
                request.created_at,
                request.expires_at,
            ),
        )
        inserted = await cursor.fetchone()
        if inserted is not None:
            if tuple(inserted) != (request.approval_request_id, request.request_sha256):
                raise RuntimeError("inserted approval request readback mismatch")
            return RequestInsertResult.INSERTED
        existing = await self._database.execute(
            _REQUEST_BY_IDEMPOTENCY,
            (request.requester_id, request.idempotency_key),
        )
        row = await existing.fetchone()
        replay = await self._database.execute(
            _REQUEST_BY_JTI, (request.actor_assertion_jti,)
        )
        replay_row = await replay.fetchone()
        if replay_row is not None and (row is None or replay_row[0] != row[0]):
            raise RequestConflict("actor assertion JTI was replayed")
        if row is None or len(row) != 5:
            raise RuntimeError("approval request idempotency conflict is unreadable")
        if (
            row[1] != request.requester_id
            or row[3] != request.idempotency_key
            or row[4] != request.request_sha256
        ):
            raise RequestConflict(
                "request idempotency key conflicts with existing content"
            )
        return RequestInsertResult.ALREADY_RECORDED

    async def get(self, approval_request_id: str) -> Sequence[object] | None:
        cursor = await self._database.execute(_GET_REQUEST, (approval_request_id,))
        return await cursor.fetchone()

    async def get_by_idempotency(
        self, requester_id: str, idempotency_key: str
    ) -> Sequence[object] | None:
        cursor = await self._database.execute(
            _GET_REQUEST_BY_IDEMPOTENCY, (requester_id, idempotency_key)
        )
        return await cursor.fetchone()

    async def list_visible(
        self,
        *,
        actor_id: str,
        actor_roles: Sequence[str],
        world_id: str,
        run_id: str,
        branch_id: str,
        cursor_created_at: datetime | None,
        cursor_request_id: str | None,
        limit: int,
    ) -> Sequence[Sequence[object]]:
        """Filter participant visibility and exact world/run/branch in SQL before paging."""
        if not all(value.strip() for value in (actor_id, world_id, run_id, branch_id)):
            raise ValueError("authenticated actor and approval scope are required")
        if not 1 <= limit <= 101:
            raise ValueError("approval listing limit must be in [1, 101]")
        if (cursor_created_at is None) != (cursor_request_id is None):
            raise ValueError("approval listing cursor is incomplete")
        if cursor_created_at is not None and (
            cursor_created_at.tzinfo is None or cursor_created_at.utcoffset() is None
        ):
            raise ValueError("approval listing cursor timestamp must be aware")
        result = await self._database.execute(
            _LIST_VISIBLE_REQUESTS,
            (
                world_id,
                run_id,
                branch_id,
                actor_id,
                list(actor_roles),
                cursor_created_at,
                cursor_created_at,
                cursor_request_id,
                limit,
            ),
        )
        rows: list[Sequence[object]] = []
        while (row := await result.fetchone()) is not None:
            rows.append(row)
        return rows

    async def record_decision_key(
        self,
        *,
        approval_request_id: str,
        approver_id: str,
        idempotency_key: str,
        payload_sha256: str,
        actor_assertion_jti: str,
        approval_record_id: str,
        recorded_at: datetime,
    ) -> RequestInsertResult:
        """Claim the assertion and decision key in the caller's decision transaction."""
        if recorded_at.tzinfo is None or recorded_at.utcoffset() is None:
            raise ValueError("decision record time must be timezone-aware")
        cursor = await self._database.execute(
            _INSERT_DECISION_KEY,
            (
                approval_request_id,
                approver_id,
                idempotency_key,
                payload_sha256,
                actor_assertion_jti,
                approval_record_id,
                recorded_at,
            ),
        )
        inserted = await cursor.fetchone()
        if inserted is not None:
            if tuple(inserted) != (approval_record_id,):
                raise RuntimeError("decision idempotency readback mismatch")
            return RequestInsertResult.INSERTED
        existing = await self._database.execute(
            _DECISION_BY_IDEMPOTENCY,
            (approval_request_id, approver_id, idempotency_key),
        )
        row = await existing.fetchone()
        if row is None:
            replay = await self._database.execute(
                _DECISION_BY_JTI, (actor_assertion_jti,)
            )
            row = await replay.fetchone()
            if row is not None:
                raise RequestConflict("actor assertion jti has already been consumed")
            raise RequestConflict("decision key conflicts with another request")
        if (
            len(row) != 3
            or row[0] != payload_sha256
            or row[1] != actor_assertion_jti
            or row[2] != approval_record_id
        ):
            raise RequestConflict(
                "decision idempotency key conflicts with existing content"
            )
        return RequestInsertResult.ALREADY_RECORDED
