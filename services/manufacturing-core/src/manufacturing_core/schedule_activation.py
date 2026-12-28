"""Fail-closed validation of the trusted facts required by ActivateSchedule@v1.

The request is only a reference to a proposal, schedule revision and evidence.
Validation evidence, approval, policy, world and current source state must be
loaded by server-side ports; this module never treats request fields as proof.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


class ScheduleActivationRejected(ValueError):
    """Stable rejection reason for a missing, stale or unbound activation fact."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ActivateScheduleRequest:
    command_id: str
    idempotency_key: str
    world_id: str
    proposal_id: str
    schedule_id: str
    schedule_revision: str
    run_id: str
    branch_id: str
    validator_evidence_id: str
    validator_evidence_digest: str
    approval_id: str
    policy_revision: str
    expires_at: datetime


@dataclass(frozen=True)
class CurrentScheduleSource:
    world_id: str
    world_kind: str
    run_id: str
    branch_id: str
    source_revision: str
    source_digest: str


@dataclass(frozen=True)
class IndependentValidation:
    evidence_id: str
    evidence_digest: str
    validator_id: str
    status: str
    proposal_id: str
    schedule_id: str
    schedule_revision: str
    world_id: str
    run_id: str
    branch_id: str
    source_revision: str
    source_digest: str
    checked_at: datetime


@dataclass(frozen=True)
class BoundHumanApproval:
    approval_id: str
    approver_id: str
    proposer_id: str
    authenticated: bool
    human: bool
    roles: frozenset[str]
    proposal_id: str
    schedule_id: str
    schedule_revision: str
    world_id: str
    policy_revision: str
    approved_at: datetime
    expires_at: datetime
    revoked: bool = False


@dataclass(frozen=True)
class ActiveScheduleFact:
    world_id: str
    schedule_id: str
    schedule_revision: str
    proposal_id: str
    run_id: str
    branch_id: str
    source_revision: str
    source_digest: str
    validator_evidence_id: str
    validator_evidence_digest: str
    approval_id: str
    approver_id: str
    policy_revision: str
    activated_at: datetime


@dataclass(frozen=True)
class ScheduleActivationPolicyFact:
    action: str
    decision: str
    revision: str
    human_approval_required: bool


@dataclass(frozen=True)
class TrustedScheduleActivationPrincipal:
    """Constructed only from verified service-token claims by Core middleware."""

    client_id: str
    scopes: frozenset[str]


class ScheduleActivationFactsPort(Protocol):
    """Server-side sources; request payloads never supply these facts."""

    def current_source(self, world_id: str) -> CurrentScheduleSource | None: ...

    def validation(self, evidence_id: str) -> IndependentValidation | None: ...

    def approval(self, approval_id: str) -> BoundHumanApproval | None: ...

    def policy(self, proposal_id: str) -> ScheduleActivationPolicyFact | None: ...


class ScheduleActivationWriter(Protocol):
    def activate(
        self,
        activation_id: UUID,
        idempotency_key: str,
        fact: ActiveScheduleFact,
        *,
        correlation_id: str,
        created_at: datetime,
    ) -> bool: ...


def _ident(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and not any(char.isspace() for char in value)
    )


def _utc(value: object) -> bool:
    return isinstance(value, datetime) and value.utcoffset() == UTC.utcoffset(value)


def authorize_activation_facts(
    request: ActivateScheduleRequest,
    *,
    source: CurrentScheduleSource,
    validation: IndependentValidation,
    approval: BoundHumanApproval,
    policy_action: str,
    policy_decision: str,
    policy_revision: str,
    human_approval_required: bool,
    authenticated_client_id: str,
    authenticated_scopes: frozenset[str],
    now: datetime,
) -> ActiveScheduleFact:
    """Return a durable fact only when every exact trusted binding is current."""
    if not isinstance(now, datetime) or not _utc(now):
        raise ScheduleActivationRejected("CLOCK_INVALID")
    if not isinstance(request, ActivateScheduleRequest):
        raise ScheduleActivationRejected("REQUEST_INVALID")
    request_fields = (
        request.command_id,
        request.idempotency_key,
        request.world_id,
        request.proposal_id,
        request.schedule_id,
        request.schedule_revision,
        request.run_id,
        request.branch_id,
        request.validator_evidence_id,
        request.approval_id,
        request.policy_revision,
    )
    if not all(_ident(value) for value in request_fields):
        raise ScheduleActivationRejected("REQUEST_BINDING_MISSING")
    if not _DIGEST.fullmatch(request.validator_evidence_digest):
        raise ScheduleActivationRejected("VALIDATION_DIGEST_INVALID")
    if (
        authenticated_client_id != "cap-automation-schedule-activation"
        or authenticated_scopes != frozenset({"core:schedule:activate"})
    ):
        raise ScheduleActivationRejected("SERVICE_IDENTITY_DENIED")
    if (
        policy_action != "ActivateSchedule"
        or policy_decision != "HUMAN_REQUIRED"
        or not human_approval_required
        or policy_revision != request.policy_revision
    ):
        raise ScheduleActivationRejected("POLICY_BINDING_INVALID")
    if (
        not isinstance(source, CurrentScheduleSource)
        or not all(
            _ident(value)
            for value in (
                source.world_id,
                source.world_kind,
                source.run_id,
                source.branch_id,
                source.source_revision,
            )
        )
        or not _DIGEST.fullmatch(source.source_digest)
    ):
        raise ScheduleActivationRejected("CURRENT_SOURCE_UNAVAILABLE")
    if source.world_kind != "PRIMARY":
        raise ScheduleActivationRejected("WORLD_NOT_PRIMARY")
    if (source.world_id, source.run_id, source.branch_id) != (
        request.world_id,
        request.run_id,
        request.branch_id,
    ):
        raise ScheduleActivationRejected("SOURCE_CONTEXT_MISMATCH")
    if not isinstance(validation, IndependentValidation):
        raise ScheduleActivationRejected("VALIDATION_UNAVAILABLE")
    validation_binding = (
        validation.evidence_id,
        validation.evidence_digest,
        validation.validator_id,
        validation.proposal_id,
        validation.schedule_id,
        validation.schedule_revision,
        validation.world_id,
        validation.run_id,
        validation.branch_id,
        validation.source_revision,
        validation.source_digest,
    )
    if not all(_ident(value) for value in validation_binding):
        raise ScheduleActivationRejected("VALIDATION_BINDING_MISSING")
    if not _DIGEST.fullmatch(validation.evidence_digest) or not _DIGEST.fullmatch(
        validation.source_digest
    ):
        raise ScheduleActivationRejected("VALIDATION_DIGEST_INVALID")
    if validation.status != "VALID" or not _utc(validation.checked_at):
        raise ScheduleActivationRejected("VALIDATION_NOT_VALID")
    if validation.validator_id != "schedule-validator":
        raise ScheduleActivationRejected("VALIDATOR_NOT_INDEPENDENT")
    if (
        validation.evidence_id != request.validator_evidence_id
        or validation.evidence_digest != request.validator_evidence_digest
        or validation.proposal_id != request.proposal_id
        or validation.schedule_id != request.schedule_id
        or validation.schedule_revision != request.schedule_revision
        or validation.world_id != source.world_id
        or validation.run_id != source.run_id
        or validation.branch_id != source.branch_id
        or validation.source_revision != source.source_revision
        or validation.source_digest != source.source_digest
    ):
        raise ScheduleActivationRejected("VALIDATION_BINDING_MISMATCH")
    if not isinstance(approval, BoundHumanApproval):
        raise ScheduleActivationRejected("APPROVAL_UNAVAILABLE")
    approval_fields = (
        approval.approval_id,
        approval.approver_id,
        approval.proposer_id,
        approval.proposal_id,
        approval.schedule_id,
        approval.schedule_revision,
        approval.world_id,
        approval.policy_revision,
    )
    if not all(_ident(value) for value in approval_fields):
        raise ScheduleActivationRejected("APPROVAL_BINDING_MISSING")
    if (
        not approval.authenticated
        or not approval.human
        or approval.revoked
        or "MANUFACTURING_OPERATIONS" not in approval.roles
    ):
        raise ScheduleActivationRejected("APPROVAL_AUTHORITY_INVALID")
    if approval.approver_id == approval.proposer_id:
        raise ScheduleActivationRejected("SELF_APPROVAL")
    if (
        approval.approval_id != request.approval_id
        or approval.proposal_id != request.proposal_id
        or approval.schedule_id != request.schedule_id
        or approval.schedule_revision != request.schedule_revision
        or approval.world_id != source.world_id
        or approval.policy_revision != policy_revision
    ):
        raise ScheduleActivationRejected("APPROVAL_BINDING_MISMATCH")
    if not _utc(approval.approved_at) or not _utc(approval.expires_at):
        raise ScheduleActivationRejected("APPROVAL_TIME_INVALID")
    if not _utc(request.expires_at) or request.expires_at != approval.expires_at:
        raise ScheduleActivationRejected("APPROVAL_EXPIRY_MISMATCH")
    if now < approval.approved_at:
        raise ScheduleActivationRejected("APPROVAL_NOT_YET_VALID")
    if now >= approval.expires_at:
        raise ScheduleActivationRejected("APPROVAL_EXPIRED")
    # Freshness is established by exact equality with the current canonical
    # source revision/digest above. Do not invent a time-to-live that is absent
    # from the Validator contract or governing policy.
    if validation.checked_at > now:
        raise ScheduleActivationRejected("VALIDATION_STALE")
    return ActiveScheduleFact(
        world_id=source.world_id,
        schedule_id=request.schedule_id,
        schedule_revision=request.schedule_revision,
        proposal_id=request.proposal_id,
        run_id=source.run_id,
        branch_id=source.branch_id,
        source_revision=source.source_revision,
        source_digest=source.source_digest,
        validator_evidence_id=validation.evidence_id,
        validator_evidence_digest=validation.evidence_digest,
        approval_id=approval.approval_id,
        approver_id=approval.approver_id,
        policy_revision=policy_revision,
        activated_at=now,
    )


def accept_schedule_activation(
    request: ActivateScheduleRequest,
    *,
    principal: TrustedScheduleActivationPrincipal,
    facts: ScheduleActivationFactsPort,
    writer: ScheduleActivationWriter,
    correlation_id: str,
    now: datetime,
) -> tuple[ActiveScheduleFact, bool]:
    """Resolve authoritative server-side facts, validate, then persist in caller TX."""
    source = facts.current_source(request.world_id)
    if source is None:
        raise ScheduleActivationRejected("CURRENT_SOURCE_UNAVAILABLE")
    validation = facts.validation(request.validator_evidence_id)
    if validation is None:
        raise ScheduleActivationRejected("VALIDATION_UNAVAILABLE")
    approval = facts.approval(request.approval_id)
    if approval is None:
        raise ScheduleActivationRejected("APPROVAL_UNAVAILABLE")
    policy = facts.policy(request.proposal_id)
    if policy is None:
        raise ScheduleActivationRejected("POLICY_UNAVAILABLE")
    if not isinstance(principal, TrustedScheduleActivationPrincipal):
        raise ScheduleActivationRejected("TRUSTED_SERVICE_PRINCIPAL_REQUIRED")
    fact = authorize_activation_facts(
        request,
        source=source,
        validation=validation,
        approval=approval,
        policy_action=policy.action,
        policy_decision=policy.decision,
        policy_revision=policy.revision,
        human_approval_required=policy.human_approval_required,
        authenticated_client_id=principal.client_id,
        authenticated_scopes=principal.scopes,
        now=now,
    )
    try:
        activation_id = UUID(request.command_id)
    except (ValueError, AttributeError) as exc:
        raise ScheduleActivationRejected("COMMAND_ID_INVALID") from exc
    return (
        fact,
        writer.activate(
            activation_id,
            request.idempotency_key,
            fact,
            correlation_id=correlation_id,
            created_at=now,
        ),
    )
