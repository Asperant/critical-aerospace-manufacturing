"""Trusted HITL approval lookup and one-time consumption boundary.

The canonical WP-HITL-002 ApprovalRequestBinding supplies policy authority,
role and quorum requirements. Verification is read-only; consumption is a
separate HITL database fact and does not imply command execution.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, cast
from uuid import uuid4

from cap_approval_binding.model import (
    ApprovalAuthorityBinding,
    ApprovalBindingError,
    ApprovalRequestBinding,
)

from cap_approval_audit.records import ActorType, RevisionBindingSnapshot

_CANONICAL_FIELDS = (
    "action_proposal_id",
    "proposal_revision",
    "recovery_plan_id",
    "recovery_plan_content_digest",
    "schedule_candidate_id",
    "target",
    "world_id",
    "base_revision",
    "decision_context_version",
    "authority",
)
_ACTION_FIELDS = frozenset(
    {
        "action_type",
        "directive_id",
        "directive_revision",
        "target_scope",
        "target_revision",
        "expected_revision",
        "run_id",
        "branch_id",
        "policy_version",
        "expires_at",
        "idempotency_key",
        "route_visit_id",
        "operation_id",
        "requested_by",
    }
)
_REQUIRED = frozenset(_CANONICAL_FIELDS) | _ACTION_FIELDS
_SCHEDULE_REQUIRED = frozenset(
    {
        "action_type",
        "action_proposal_id",
        "proposal_revision",
        "schedule_candidate_id",
        "target_revision",
        "world_id",
        "run_id",
        "branch_id",
        "policy_version",
        "expires_at",
        "idempotency_key",
        "requested_by",
        "authority",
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
        if self.binding.get("action_type") == "ActivateSchedule@v1":
            missing = _SCHEDULE_REQUIRED - self.binding.keys()
            if missing:
                raise ValueError(
                    f"approval binding is missing fields: {sorted(missing)}"
                )
            for key in _SCHEDULE_REQUIRED - {"authority"}:
                value = self.binding[key]
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(
                        f"approval binding {key} must be a nonblank string"
                    )
            self.canonical_authority()
            RevisionBindingSnapshot.capture(self.binding)
            return
        missing = _REQUIRED - self.binding.keys()
        if missing:
            raise ValueError(f"approval binding is missing fields: {sorted(missing)}")
        for key in _REQUIRED - {
            "authority",
            "target_scope",
            "recovery_plan_id",
            "recovery_plan_content_digest",
            "schedule_candidate_id",
        }:
            value = self.binding[key]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"approval binding {key} must be a nonblank string")
        if self.binding["action_type"] != "ExecuteApprovedReworkDirective.v1":
            raise ValueError("approval binding action_type is not supported")
        if self.binding["base_revision"] != self.binding["expected_revision"]:
            raise ValueError("base_revision must equal the expected target revision")
        if (
            self.binding["action_proposal_id"] == ""
            or self.binding["proposal_revision"] == ""
        ):
            raise ValueError("canonical proposal identity and revision are required")
        scope = self.binding["target_scope"]
        if not isinstance(scope, Mapping):
            raise ValueError("target_scope must be an object")
        target_scope = cast(Mapping[str, object], scope)
        target_id = target_scope.get("target_id")
        if (
            not isinstance(target_id, str)
            or target_id != self.binding["target"]
            or set(target_scope) - {"target_id", "lot_id", "component_id"}
            or not any(target_scope.get(k) for k in ("lot_id", "component_id"))
            or any(
                not isinstance(v, str) or not v.strip() for v in target_scope.values()
            )
        ):
            raise ValueError(
                "target_scope must bind its canonical target to a lot or component"
            )
        self.canonical_binding()
        RevisionBindingSnapshot.capture(self.binding)

    def canonical_authority(self) -> ApprovalAuthorityBinding:
        """Validate authority metadata for both lot and schedule-activation bindings."""
        authority = self.binding["authority"]
        if not isinstance(authority, Mapping):
            raise ValueError("authority binding must be an object")
        authority_fields = dict(cast(Mapping[str, object], authority))
        roles = authority_fields.get("required_approver_roles")
        if isinstance(roles, list):
            authority_fields["required_approver_roles"] = tuple(roles)
        try:
            authority_binding = ApprovalAuthorityBinding.from_mapping(authority_fields)
        except (ApprovalBindingError, TypeError) as exc:
            raise ValueError("canonical ApprovalAuthorityBinding is invalid") from exc
        if authority_binding.policy_version != self.binding["policy_version"]:
            raise ValueError("canonical policy version differs from execution binding")
        if self.binding.get("action_type") == "ActivateSchedule@v1" and (
            authority_binding.action_id != "ActivateSchedule"
            or authority_binding.action_version != 1
        ):
            raise ValueError("canonical policy action differs from ActivateSchedule@v1")
        return authority_binding

    def canonical_binding(self) -> ApprovalRequestBinding:
        """Validate the existing WP-HITL-002 approval-authority binding fields."""
        fields: dict[str, object] = {
            key: self.binding[key] for key in _CANONICAL_FIELDS
        }
        authority = fields["authority"]
        if not isinstance(authority, Mapping):
            raise ValueError("authority binding must be an object")
        authority_fields = dict(cast(Mapping[str, object], authority))
        roles = authority_fields.get("required_approver_roles")
        if isinstance(roles, list):
            authority_fields["required_approver_roles"] = tuple(roles)
        fields["authority"] = authority_fields
        try:
            canonical = ApprovalRequestBinding.from_mapping(fields)
        except (ApprovalBindingError, TypeError) as exc:
            raise ValueError("canonical ApprovalRequestBinding is invalid") from exc
        authority_binding = canonical.authority
        if (
            authority_binding.action_id != "ExecuteApprovedReworkDirective"
            or authority_binding.action_version != 1
        ):
            raise ValueError(
                "canonical policy action differs from ExecuteApprovedReworkDirective.v1"
            )
        if authority_binding.policy_version != self.binding["policy_version"]:
            raise ValueError("canonical policy version differs from execution binding")
        return canonical


@dataclass(frozen=True, slots=True)
class VerifiedApproval:
    approval_request_id: str
    approval_record_ids: tuple[str, ...]
    binding_sha256: str
    authenticated_consumer_id: str
    requester_id: str
    approver_ids: tuple[str, ...]
    approver_roles: tuple[str, ...]
    policy_version: str
    expires_at: datetime
    verified_at: datetime
    world_id: str
    run_id: str
    branch_id: str


@dataclass(frozen=True, slots=True)
class ApprovalConsumptionReceipt:
    consumption_id: str
    approval_request_id: str
    approval_record_ids: tuple[str, ...]
    idempotency_key: str
    binding_sha256: str
    authenticated_consumer_id: str
    expires_at: datetime
    consumed_at: datetime


_LOOKUP = """SELECT record_json, record_sha256 FROM audit.approval_records
WHERE approval_request_id = %s ORDER BY recorded_at, approval_record_id"""
_CONSUME = """INSERT INTO audit.approval_consumptions
(consumption_id, approval_request_id, approval_record_ids, idempotency_key,
 binding_sha256, authenticated_consumer_id, consumed_at)
VALUES (%s, %s, %s::jsonb, %s, %s, %s, %s)
ON CONFLICT (approval_request_id) DO NOTHING
RETURNING consumption_id, consumed_at"""
_EXISTING = """SELECT consumption_id, approval_record_ids, idempotency_key,
 binding_sha256, authenticated_consumer_id, consumed_at
FROM audit.approval_consumptions WHERE approval_request_id = %s"""


class PostgresApprovalVerifier:
    """Trusted decision lookup plus a distinct, durable one-time consume step."""

    def __init__(self, connection: Database) -> None:
        self._connection = connection

    async def verify(
        self, request: ApprovalVerificationRequest, *, now: datetime | None = None
    ) -> VerifiedApproval:
        """Read and verify exact approval facts and policy-bound distinct-human quorum."""
        instant = now or datetime.now(UTC)
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("now must include a timezone")
        if await self._existing_receipt(request) is not None:
            raise ApprovalVerificationError(
                "approval request has already been consumed"
            )
        expected = RevisionBindingSnapshot.capture(request.binding)
        authority = (
            request.canonical_authority()
            if request.binding.get("action_type") == "ActivateSchedule@v1"
            else request.canonical_binding().authority
        )
        try:
            expires = datetime.fromisoformat(cast(str, request.binding["expires_at"]))
        except (TypeError, ValueError) as exc:
            raise ApprovalVerificationError("approval expiry is invalid") from exc
        if expires.tzinfo is None or instant >= expires:
            raise ApprovalVerificationError("approval is expired")

        cursor = await self._connection.execute(_LOOKUP, (request.approval_request_id,))
        approvals: list[tuple[str, str, str]] = []
        denied = False
        while (row := await cursor.fetchone()) is not None:
            if len(row) != 2:
                raise ApprovalVerificationError(
                    "approval lookup returned malformed row"
                )
            record: object = row[0]
            record_digest: object = row[1]
            if isinstance(record, str):
                try:
                    record = json.loads(record)
                except json.JSONDecodeError as exc:
                    raise ApprovalVerificationError(
                        "stored approval JSON is invalid"
                    ) from exc
            if not isinstance(record, Mapping):
                raise ApprovalVerificationError("stored approval record is malformed")
            item = cast(Mapping[str, object], record)
            try:
                canonical_record = json.dumps(
                    item,
                    ensure_ascii=False,
                    allow_nan=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            except (TypeError, ValueError) as exc:
                raise ApprovalVerificationError(
                    "stored approval record is not canonical JSON"
                ) from exc
            if (
                not isinstance(record_digest, str)
                or hashlib.sha256(canonical_record).hexdigest() != record_digest
            ):
                raise ApprovalVerificationError(
                    "stored approval record digest is invalid"
                )
            if item.get("approval_request_id") != request.approval_request_id:
                raise ApprovalVerificationError(
                    "lookup returned another approval request"
                )
            if item.get("decision") != "APPROVED":
                denied = True
                continue
            if item.get("action_class") != request.binding["action_type"]:
                continue
            if item.get("proposal_ref") != request.binding["action_proposal_id"]:
                continue
            if item.get("plan_ref") != request.binding.get("recovery_plan_id"):
                continue
            stored_plan_digest = item.get("plan_sha256")
            bound_plan_digest = request.binding.get("recovery_plan_content_digest")
            normalized_plan_digest = (
                bound_plan_digest.removeprefix("sha256:")
                if isinstance(bound_plan_digest, str)
                else None
            )
            if stored_plan_digest != normalized_plan_digest:
                continue
            binding, actor, policy = (
                item.get("revision_binding"),
                item.get("actor"),
                item.get("policy"),
            )
            if (
                not isinstance(binding, Mapping)
                or not isinstance(actor, Mapping)
                or not isinstance(policy, Mapping)
            ):
                raise ApprovalVerificationError(
                    "stored binding, actor, or policy is malformed"
                )
            binding_obj = cast(Mapping[str, object], binding)
            actor_obj = cast(Mapping[str, object], actor)
            policy_obj = cast(Mapping[str, object], policy)
            if binding_obj.get("canonical_json") != expected.canonical_json:
                continue
            if binding_obj.get("sha256") != expected.sha256:
                raise ApprovalVerificationError("stored binding digest is invalid")
            if actor_obj.get("actor_type") != ActorType.HUMAN.value:
                raise ApprovalVerificationError(
                    "approver is not an authenticated human"
                )
            approver = actor_obj.get("principal_id")
            role = actor_obj.get("role")
            if (
                not isinstance(approver, str)
                or not approver.strip()
                or not isinstance(role, str)
            ):
                raise ApprovalVerificationError(
                    "authenticated approver identity or role is missing"
                )
            if approver == request.binding["requested_by"]:
                raise ApprovalVerificationError("self-approval is prohibited")
            if role not in authority.required_approver_roles:
                continue
            if (
                policy_obj.get("version") != authority.policy_version
                or policy_obj.get("result") != authority.decision
            ):
                continue
            if (
                item.get("world_id") != request.binding["world_id"]
                or item.get("action_outcome") != "NOT_EXECUTED"
            ):
                continue
            times = item.get("timestamps")
            if not isinstance(times, Mapping):
                raise ApprovalVerificationError("approval timestamps are malformed")
            try:
                decided = datetime.fromisoformat(cast(str, times["decided_at"]))
            except (KeyError, TypeError, ValueError) as exc:
                raise ApprovalVerificationError(
                    "approval decision timestamp is invalid"
                ) from exc
            if decided.tzinfo is None or decided > instant or decided >= expires:
                continue
            record_id = item.get("approval_record_id")
            if not isinstance(record_id, str) or not record_id.strip():
                raise ApprovalVerificationError("approval record identity is missing")
            approvals.append((record_id, approver, role))

        if denied:
            raise ApprovalVerificationError(
                "approval request contains a non-approval decision"
            )
        by_actor: dict[str, tuple[str, str, str]] = {}
        for approval in approvals:
            record_id, actor_id, _ = approval
            previous = by_actor.get(actor_id)
            if previous is not None and previous[0] != record_id:
                continue
            by_actor[actor_id] = approval
        selected = sorted(by_actor.values(), key=lambda value: (value[1], value[0]))
        required = authority.required_approval_count
        if len(selected) < required:
            raise ApprovalVerificationError("approved decision quorum is incomplete")
        selected = selected[:required]
        if authority.dual_approval_required:
            selected_roles = tuple(row[2] for row in selected)
            if len(set(selected_roles)) != required or set(selected_roles) != set(
                authority.required_approver_roles
            ):
                raise ApprovalVerificationError(
                    "approved decision quorum does not satisfy distinct required roles"
                )
        return VerifiedApproval(
            request.approval_request_id,
            tuple(row[0] for row in selected),
            expected.sha256,
            request.authenticated_consumer_id,
            cast(str, request.binding["requested_by"]),
            tuple(row[1] for row in selected),
            tuple(row[2] for row in selected),
            authority.policy_version,
            expires,
            instant,
            cast(str, request.binding["world_id"]),
            cast(str, request.binding["run_id"]),
            cast(str, request.binding["branch_id"]),
        )

    async def consume(
        self, request: ApprovalVerificationRequest, *, now: datetime | None = None
    ) -> ApprovalConsumptionReceipt:
        """Verify and persist consumption; the receiver still owns command execution."""
        existing = await self._existing_receipt(request)
        if existing is not None:
            return existing
        verified = await self.verify(request, now=now)
        consumed_at = now or datetime.now(UTC)
        candidate = str(uuid4())
        approval_ids_json = json.dumps(
            list(verified.approval_record_ids), separators=(",", ":")
        )
        cursor = await self._connection.execute(
            _CONSUME,
            (
                candidate,
                verified.approval_request_id,
                approval_ids_json,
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
                verified.approval_record_ids,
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
        ident, record_ids_value, key, digest, consumer, at = row
        if isinstance(record_ids_value, str):
            try:
                record_ids_value = json.loads(record_ids_value)
            except json.JSONDecodeError as exc:
                raise ApprovalVerificationError(
                    "consumption approval list is invalid"
                ) from exc
        if not isinstance(record_ids_value, list) or any(
            not isinstance(item, str) for item in record_ids_value
        ):
            raise ApprovalVerificationError("consumption approval list is malformed")
        expected_digest = RevisionBindingSnapshot.capture(request.binding).sha256
        if (key, digest, consumer) != (
            request.binding["idempotency_key"],
            expected_digest,
            request.authenticated_consumer_id,
        ):
            raise ApprovalConsumptionConflict(
                "approval was consumed by another binding or consumer"
            )
        expires = datetime.fromisoformat(cast(str, request.binding["expires_at"]))
        return ApprovalConsumptionReceipt(
            cast(str, ident),
            request.approval_request_id,
            tuple(record_ids_value),
            cast(str, key),
            cast(str, digest),
            cast(str, consumer),
            expires,
            cast(datetime, at),
        )
