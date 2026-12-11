"""Trusted HITL approval lookup and one-time consumption boundary.

Verification is read-only. Consumption is a separate HITL database fact and does
not imply that a receiving service durably executed its command.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, cast
from uuid import uuid4

from cap_approval_audit.records import ActorType, RevisionBindingSnapshot

_REQUIRED = frozenset(
    {
        "action_type",
        "directive_id",
        "directive_revision",
        "proposal_id",
        "proposal_revision",
        "target_scope",
        "base_revision",
        "expected_revision",
        "world_id",
        "policy_version",
        "expires_at",
        "idempotency_key",
        "route_visit_id",
        "operation_id",
        "requested_by",
    }
)


class ApprovalVerificationError(RuntimeError):
    """Approval is absent, ambiguous, stale, mismatched, or otherwise unsafe."""


class ApprovalConsumptionConflict(ApprovalVerificationError):
    """A request was already consumed under another binding or consumer."""


class Cursor(Protocol):
    async def fetchone(self) -> Sequence[object] | None: ...


class Database(Protocol):
    async def execute(self, query: str, params: Sequence[object]) -> Cursor: ...


@dataclass(frozen=True, slots=True)
class ApprovalVerificationRequest:
    approval_request_id: str
    binding: Mapping[str, object]
    authenticated_consumer_id: str

    def __post_init__(self) -> None:
        if (
            not self.approval_request_id.strip()
            or not self.authenticated_consumer_id.strip()
        ):
            raise ValueError("approval request and authenticated consumer are required")
        missing = _REQUIRED - self.binding.keys()
        if missing:
            raise ValueError(f"approval binding is missing fields: {sorted(missing)}")
        for key in _REQUIRED - {"target_scope"}:
            value = self.binding[key]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"approval binding {key} must be a nonblank string")
        if self.binding["action_type"] != "ExecuteApprovedReworkDirective.v1":
            raise ValueError("approval binding action_type is not supported")
        if self.binding["base_revision"] != self.binding["expected_revision"]:
            raise ValueError("base_revision must equal the expected target revision")
        target = self.binding["target_scope"]
        if not isinstance(target, Mapping):
            raise ValueError("target_scope must bind a lot or component")
        target_object = cast(Mapping[str, object], target)
        if not any(target_object.get(k) for k in ("lot_id", "component_id")):
            raise ValueError("target_scope must bind a lot or component")
        if set(target_object) - {"lot_id", "component_id"} or any(
            not isinstance(value, str) or not value.strip()
            for value in target_object.values()
        ):
            raise ValueError("target_scope contains an invalid target reference")
        RevisionBindingSnapshot.capture(self.binding)


@dataclass(frozen=True, slots=True)
class VerifiedApproval:
    approval_request_id: str
    approval_record_id: str
    binding_sha256: str
    authenticated_consumer_id: str
    approver_id: str
    policy_version: str
    expires_at: datetime
    verified_at: datetime


@dataclass(frozen=True, slots=True)
class ApprovalConsumptionReceipt:
    consumption_id: str
    approval_request_id: str
    approval_record_id: str
    idempotency_key: str
    binding_sha256: str
    authenticated_consumer_id: str
    expires_at: datetime
    consumed_at: datetime


_LOOKUP = """SELECT record_json FROM audit.approval_records
WHERE approval_request_id = %s ORDER BY recorded_at, approval_record_id"""
_CONSUME = """INSERT INTO audit.approval_consumptions
(consumption_id, approval_request_id, approval_record_id, idempotency_key,
 binding_sha256, authenticated_consumer_id, consumed_at)
VALUES (%s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (approval_request_id) DO NOTHING
RETURNING consumption_id, consumed_at"""
_EXISTING = """SELECT consumption_id, approval_record_id, idempotency_key,
 binding_sha256, authenticated_consumer_id, consumed_at
FROM audit.approval_consumptions WHERE approval_request_id = %s"""


class PostgresApprovalVerifier:
    """Trusted decision lookup plus a distinct, durable one-time consume step."""

    def __init__(self, connection: Database) -> None:
        self._connection = connection

    async def verify(
        self, request: ApprovalVerificationRequest, *, now: datetime | None = None
    ) -> VerifiedApproval:
        """Read and verify one exact current approval. This method has no writes."""
        instant = now or datetime.now(UTC)
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("now must include a timezone")
        expected = RevisionBindingSnapshot.capture(request.binding)
        cursor = await self._connection.execute(_LOOKUP, (request.approval_request_id,))
        matches: list[tuple[str, str, datetime]] = []
        while (row := await cursor.fetchone()) is not None:
            if len(row) != 1:
                raise ApprovalVerificationError(
                    "approval lookup returned malformed row"
                )
            record: object = row[0]
            if isinstance(record, str):
                try:
                    record = json.loads(record)
                except json.JSONDecodeError as exc:
                    raise ApprovalVerificationError(
                        "stored approval JSON is invalid"
                    ) from exc
            if not isinstance(record, Mapping):
                raise ApprovalVerificationError("stored approval record is malformed")
            record_object = cast(Mapping[str, object], record)
            if record_object.get("approval_request_id") != request.approval_request_id:
                raise ApprovalVerificationError(
                    "lookup returned another approval request"
                )
            if record_object.get("decision") != "APPROVED":
                continue
            if record_object.get("action_class") != request.binding["action_type"]:
                continue
            if record_object.get("proposal_ref") != request.binding["proposal_id"]:
                continue
            binding, actor, policy = (
                record_object.get("revision_binding"),
                record_object.get("actor"),
                record_object.get("policy"),
            )
            if (
                not isinstance(binding, Mapping)
                or not isinstance(actor, Mapping)
                or not isinstance(policy, Mapping)
            ):
                raise ApprovalVerificationError(
                    "stored binding, actor, or policy is malformed"
                )
            binding_object = cast(Mapping[str, object], binding)
            actor_object = cast(Mapping[str, object], actor)
            policy_object = cast(Mapping[str, object], policy)
            if binding_object.get("canonical_json") != expected.canonical_json:
                continue
            if binding_object.get("sha256") != expected.sha256:
                raise ApprovalVerificationError("stored binding digest is invalid")
            if actor_object.get("actor_type") != ActorType.HUMAN.value:
                raise ApprovalVerificationError(
                    "approver is not an authenticated human"
                )
            approver = actor_object.get("principal_id")
            if not isinstance(approver, str) or not approver.strip():
                raise ApprovalVerificationError(
                    "authenticated approver identity is missing"
                )
            if approver == request.binding["requested_by"]:
                raise ApprovalVerificationError("self-approval is prohibited")
            if policy_object.get("version") != request.binding["policy_version"]:
                continue
            if (
                record_object.get("world_id") != request.binding["world_id"]
                or record_object.get("action_outcome") != "NOT_EXECUTED"
            ):
                continue
            timestamps_value = record_object.get("timestamps")
            if not isinstance(timestamps_value, Mapping):
                raise ApprovalVerificationError("approval timestamps are malformed")
            timestamps = cast(Mapping[str, object], timestamps_value)
            try:
                decided = datetime.fromisoformat(cast(str, timestamps["decided_at"]))
                expires = datetime.fromisoformat(
                    cast(str, request.binding["expires_at"])
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ApprovalVerificationError(
                    "approval freshness timestamps are invalid"
                ) from exc
            if decided.tzinfo is None or expires.tzinfo is None:
                raise ApprovalVerificationError(
                    "approval timestamps must include timezone"
                )
            if decided > instant or instant >= expires:
                continue
            record_id = record_object.get("approval_record_id")
            if not isinstance(record_id, str) or not record_id.strip():
                raise ApprovalVerificationError("approval record identity is missing")
            matches.append((record_id, approver, expires))
        if len(matches) != 1:
            raise ApprovalVerificationError(
                "no exact current approval"
                if not matches
                else "ambiguous approved decisions"
            )
        record_id, approver, expires = matches[0]
        return VerifiedApproval(
            request.approval_request_id,
            record_id,
            expected.sha256,
            request.authenticated_consumer_id,
            approver,
            cast(str, request.binding["policy_version"]),
            expires,
            instant,
        )

    async def consume(
        self, request: ApprovalVerificationRequest, *, now: datetime | None = None
    ) -> ApprovalConsumptionReceipt:
        """Verify and persist consumption; the receiving service still owns command execution."""
        # A retry after an uncertain response recovers the same immutable receipt,
        # even if the original approval expires before the caller can retry.
        existing = await self._existing_receipt(request)
        if existing is not None:
            return existing
        verified = await self.verify(request, now=now)
        consumed_at = now or datetime.now(UTC)
        candidate = str(uuid4())
        cursor = await self._connection.execute(
            _CONSUME,
            (
                candidate,
                verified.approval_request_id,
                verified.approval_record_id,
                request.binding["idempotency_key"],
                verified.binding_sha256,
                verified.authenticated_consumer_id,
                consumed_at,
            ),
        )
        inserted = await cursor.fetchone()
        if inserted is not None:
            if len(inserted) != 2 or inserted[0] != candidate:
                raise ApprovalVerificationError(
                    "consumption insert returned malformed receipt"
                )
            return ApprovalConsumptionReceipt(
                candidate,
                verified.approval_request_id,
                verified.approval_record_id,
                cast(str, request.binding["idempotency_key"]),
                verified.binding_sha256,
                verified.authenticated_consumer_id,
                verified.expires_at,
                cast(datetime, inserted[1]),
            )
        existing = await self._existing_receipt(request)
        if existing is None:
            raise ApprovalVerificationError(
                "consumption conflict could not be read back"
            )
        return existing

    async def _existing_receipt(
        self, request: ApprovalVerificationRequest
    ) -> ApprovalConsumptionReceipt | None:
        cursor = await self._connection.execute(
            _EXISTING, (request.approval_request_id,)
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        if len(row) != 6:
            raise ApprovalVerificationError("consumption row is malformed")
        ident, record_id, key, digest, consumer, at = row
        expected_digest = RevisionBindingSnapshot.capture(request.binding).sha256
        if (key, digest, consumer) != (
            request.binding["idempotency_key"],
            expected_digest,
            request.authenticated_consumer_id,
        ):
            raise ApprovalConsumptionConflict(
                "approval was consumed by another binding or consumer"
            )
        return ApprovalConsumptionReceipt(
            cast(str, ident),
            request.approval_request_id,
            cast(str, record_id),
            cast(str, key),
            cast(str, digest),
            cast(str, consumer),
            datetime.fromisoformat(cast(str, request.binding["expires_at"])),
            cast(datetime, at),
        )
