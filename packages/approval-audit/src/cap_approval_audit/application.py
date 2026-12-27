"""Pure application decisions for authenticated approval request/decision flows.

Transport middleware supplies a verified service principal and, for human
actions, an audience-bound ``VerifiedActorContext``. No request-body identity or
role value is accepted by these constructors.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, cast
from uuid import NAMESPACE_URL, uuid5

from cap_approval_audit.records import (
    ActionOutcome,
    ActorContext,
    ActorType,
    ApprovalDecision,
    ApprovalRecord,
    RevisionBindingSnapshot,
    SubjectReference,
)
from cap_approval_audit.requests import ApprovalRequestSnapshot


class VerifiedHumanContext(Protocol):
    """Narrow view of a successfully verified BFF actor assertion."""

    @property
    def subject(self) -> str: ...

    @property
    def roles(self) -> frozenset[str]: ...

    @property
    def world_id(self) -> str: ...

    @property
    def run_id(self) -> str: ...

    @property
    def branch_id(self) -> str: ...


class ApprovalApplicationError(ValueError):
    """A request or human decision fails an exact policy/binding predicate."""


@dataclass(frozen=True, slots=True)
class CreateApprovalRequest:
    idempotency_key: str
    binding: Mapping[str, object]
    presentation: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class SubmitApprovalDecision:
    request_revision: int
    binding_sha256: str
    policy_version: str | None
    decision: ApprovalDecision
    reason: str
    idempotency_key: str


def create_approval_snapshot(
    command: CreateApprovalRequest,
    *,
    authenticated_requester_id: str,
    actor_assertion_jti: str,
    request_id: str,
    now: datetime | None = None,
) -> ApprovalRequestSnapshot:
    """Create a validated immutable request from authenticated producer facts."""
    created = now or datetime.now(UTC)
    if command.binding.get("requested_by") is not None:
        raise ApprovalApplicationError("request body cannot supply requested_by")
    binding = dict(command.binding)
    binding["requested_by"] = authenticated_requester_id
    try:
        from cap_approval_audit.verification import ApprovalVerificationRequest

        verification_request = ApprovalVerificationRequest(
            request_id, binding, "hitl-approval-service"
        )
    except (TypeError, ValueError) as error:
        raise ApprovalApplicationError("approval binding is invalid") from error
    expiry_value = binding.get("expires_at")
    if not isinstance(expiry_value, str):
        raise ApprovalApplicationError("approval expiry is required")
    try:
        expiry = datetime.fromisoformat(expiry_value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ApprovalApplicationError("approval expiry is invalid") from error
    if expiry.tzinfo is None or expiry <= created:
        raise ApprovalApplicationError("approval expiry is stale")
    return ApprovalRequestSnapshot.build(
        approval_request_id=request_id,
        requester_id=authenticated_requester_id,
        actor_assertion_jti=actor_assertion_jti,
        idempotency_key=command.idempotency_key,
        binding=verification_request.binding,
        presentation=command.presentation,
        created_at=created,
        expires_at=expiry,
    )


def build_decision_record(
    request_row: Mapping[str, object],
    command: SubmitApprovalDecision,
    actor: VerifiedHumanContext,
    *,
    now: datetime | None = None,
) -> ApprovalRecord:
    """Validate a human decision and construct one append-only ApprovalRecord."""
    instant = now or datetime.now(UTC)
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("decision time must be timezone-aware")
    binding_value = request_row.get("binding")
    if not isinstance(binding_value, Mapping):
        raise ApprovalApplicationError("stored request binding is malformed")
    binding = cast(Mapping[str, object], binding_value)
    try:
        expected = RevisionBindingSnapshot.capture(binding)
    except ValueError as error:
        raise ApprovalApplicationError(
            "stored request binding digest is invalid"
        ) from error
    request_id = request_row.get("approval_request_id")
    requester_id = request_row.get("requester_id")
    created_at = request_row.get("created_at")
    if command.policy_version is not None and (
        not isinstance(request_id, str)
        or not isinstance(requester_id, str)
        or not isinstance(created_at, datetime)
        or not created_at.tzinfo
    ):
        raise ApprovalApplicationError(
            "stored request identity/timestamps are malformed"
        )
    if command.request_revision != 1:
        raise ApprovalApplicationError("approval request revision is stale")
    if command.binding_sha256 != expected.sha256:
        raise ApprovalApplicationError("approval binding digest is stale")
    if actor.subject == requester_id:
        raise ApprovalApplicationError("self-approval is prohibited")
    if (
        actor.world_id != binding.get("world_id")
        or actor.run_id != binding.get("run_id")
        or actor.branch_id != binding.get("branch_id")
    ):
        raise ApprovalApplicationError("actor scope differs from request binding")
    try:
        expires = datetime.fromisoformat(
            str(binding["expires_at"]).replace("Z", "+00:00")
        )
    except (KeyError, ValueError) as error:
        raise ApprovalApplicationError("stored request expiry is invalid") from error
    if expires.tzinfo is None or instant >= expires:
        raise ApprovalApplicationError("approval request is expired")
    authority_value = binding.get("authority")
    if not isinstance(authority_value, Mapping):
        raise ApprovalApplicationError("stored policy binding is malformed")
    authority = cast(Mapping[str, object], authority_value)
    if command.policy_version != binding.get(
        "policy_version"
    ) or command.policy_version != authority.get("policy_version"):
        raise ApprovalApplicationError("approval policy version is stale")
    required_roles = authority.get("required_approver_roles")
    if not isinstance(required_roles, list | tuple) or not required_roles:
        raise ApprovalApplicationError("required approver roles are missing")
    selected_role = next((role for role in required_roles if role in actor.roles), None)
    if not isinstance(selected_role, str):
        raise ApprovalApplicationError("authenticated human role is not authorized")
    decision_reason = command.reason.strip()
    if not decision_reason:
        raise ApprovalApplicationError("decision reason is required")
    if (
        command.decision is ApprovalDecision.APPROVED
        and command.reason != decision_reason
    ):
        raise ApprovalApplicationError(
            "decision reason must not contain surrounding whitespace"
        )
    record_id = str(
        uuid5(
            NAMESPACE_URL,
            f"cap:approval:{request_id}:{actor.subject}:{command.idempotency_key}",
        )
    )
    target_scope = binding.get("target_scope")
    if not isinstance(target_scope, Mapping):
        raise ApprovalApplicationError("target scope is malformed")
    subject_id = target_scope.get("component_id") or target_scope.get("lot_id")
    if not isinstance(subject_id, str):
        raise ApprovalApplicationError("approval subject is missing")
    return ApprovalRecord(
        approval_record_id=record_id,
        approval_request_id=request_id,
        action_class=str(binding.get("action_type")),
        subject=SubjectReference(
            "COMPONENT" if target_scope.get("component_id") else "LOT", subject_id
        ),
        proposal_ref=str(binding.get("action_proposal_id")),
        plan_ref=(
            binding.get("recovery_plan_id")
            if isinstance(binding.get("recovery_plan_id"), str)
            else None
        ),
        plan_sha256=(
            str(binding["recovery_plan_content_digest"]).removeprefix("sha256:")
            if isinstance(binding.get("recovery_plan_content_digest"), str)
            else None
        ),
        decision=command.decision,
        decision_reason=decision_reason,
        actor=ActorContext(
            actor.subject,
            ActorType.HUMAN,
            selected_role,
            str(authority.get("authority_level")),
        ),
        policy_ref=str(authority.get("policy_id")),
        policy_version=str(authority.get("policy_version")),
        policy_result=str(authority.get("decision")),
        revision_binding=expected,
        world_id=str(binding.get("world_id")),
        environment_id=str(binding.get("world_id")),
        proposed_at=created_at,
        decided_at=instant,
        action_outcome=ActionOutcome.NOT_EXECUTED,
    )
