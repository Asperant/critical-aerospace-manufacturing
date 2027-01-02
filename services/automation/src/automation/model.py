"""Strict immutable inputs, provider facts and results of the revalidation guard.

The facts below are INTERNAL port shapes of Automation. They are not published
HITL, AI, policy or validator wire contracts: none exists yet, so a real adapter
must map a producer's published contract onto them (see README). Nothing here reads
the clock, trims, case-folds or coerces a value; a wrongly typed value is rejected.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

_IDENT = re.compile(r"\S+")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")

PRIMARY = "PRIMARY"
POLICY_ALLOW = "ALLOW"
POLICY_DENY = "DENY"
VALID = "VALID"
INVALID = "INVALID"
INDEPENDENT = "INDEPENDENT_VALIDATOR"
SELF_REPORT = "PRODUCER_SELF_REPORT"
NOT_VERIFIED = "NOT_VERIFIED"


class Status(StrEnum):
    ALLOWED = "ALLOWED"
    DENIED = "DENIED"
    UNAVAILABLE = "UNAVAILABLE"


class Reason(StrEnum):
    MALFORMED_REQUEST = "MALFORMED_REQUEST"
    CLOCK_INVALID = "CLOCK_INVALID"
    COMMAND_SCHEMA_INVALID = "COMMAND_SCHEMA_INVALID"
    COMMAND_MISMATCH = "COMMAND_MISMATCH"
    PAYLOAD_MISMATCH = "PAYLOAD_MISMATCH"
    WORLD_MISMATCH = "WORLD_MISMATCH"
    ENVIRONMENT_MISMATCH = "ENVIRONMENT_MISMATCH"
    WORLD_NOT_PRIMARY = "WORLD_NOT_PRIMARY"
    BASIS_MISSING_TARGET = "BASIS_MISSING_TARGET"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    PROVIDER_MALFORMED = "PROVIDER_MALFORMED"
    STATE_STALE = "STATE_STALE"
    PRECONDITION_STALE = "PRECONDITION_STALE"
    PRECONDITION_UNVERIFIABLE = "PRECONDITION_UNVERIFIABLE"
    POLICY_DENIED = "POLICY_DENIED"
    APPROVAL_MISSING = "APPROVAL_MISSING"
    APPROVAL_INVALID = "APPROVAL_INVALID"
    APPROVAL_BINDING_MISMATCH = "APPROVAL_BINDING_MISMATCH"
    APPROVAL_NOT_YET_VALID = "APPROVAL_NOT_YET_VALID"
    APPROVAL_EXPIRED = "APPROVAL_EXPIRED"
    SELF_APPROVAL = "SELF_APPROVAL"
    VALIDATION_MISSING = "VALIDATION_MISSING"
    VALIDATION_BINDING_MISMATCH = "VALIDATION_BINDING_MISMATCH"
    VALIDATION_NOT_VALID = "VALIDATION_NOT_VALID"
    VALIDATION_NOT_INDEPENDENT = "VALIDATION_NOT_INDEPENDENT"
    IDENTITY_CONFLICT = "IDENTITY_CONFLICT"
    PRIOR_ATTEMPT_UNRESOLVED = "PRIOR_ATTEMPT_UNRESOLVED"
    ALREADY_SUBMITTED = "ALREADY_SUBMITTED"
    NO_PRIOR_ATTEMPT = "NO_PRIOR_ATTEMPT"
    RECONCILIATION_MISMATCH = "RECONCILIATION_MISMATCH"
    RECONCILIATION_UNRESOLVED = "RECONCILIATION_UNRESOLVED"
    PRIOR_EFFECT_UNAVAILABLE = "PRIOR_EFFECT_UNAVAILABLE"
    PRIOR_EFFECT_MALFORMED = "PRIOR_EFFECT_MALFORMED"
    PRIOR_EFFECT_MISMATCH = "PRIOR_EFFECT_MISMATCH"
    LEDGER_UNAVAILABLE = "LEDGER_UNAVAILABLE"


class SubmitStatus(StrEnum):
    """Core's published command outcomes; ACCEPTED is never a verified effect."""

    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    UNRESOLVED = "UNRESOLVED"
    CONFLICT = "CONFLICT"


class MalformedRequest(ValueError):
    """A request field has the wrong type or form; the message is a path only."""


def ident(value: object) -> bool:
    return isinstance(value, str) and _IDENT.fullmatch(value) is not None


def digest(value: object) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def utc(value: object) -> bool:
    """A timezone-aware instant whose offset is exactly UTC."""
    return isinstance(value, datetime) and value.utcoffset() == timedelta(0)


def as_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


@dataclass(frozen=True)
class StateRevision:
    entity_type: str
    entity_id: str
    revision: str

    def well_formed(self) -> bool:
        return all(ident(v) for v in (self.entity_type, self.entity_id, self.revision))


def _revisions(value: object, path: str) -> tuple[StateRevision, ...]:
    if not isinstance(value, list | tuple) or not value:
        raise MalformedRequest(path)
    found: list[StateRevision] = []
    for index, item in enumerate(value):
        keys = ("entity_type", "entity_id", "revision")
        if not isinstance(item, Mapping) or set(item) != set(keys):
            raise MalformedRequest(f"{path}/{index}")
        entry = StateRevision(*(item[k] for k in keys))
        if not entry.well_formed():
            raise MalformedRequest(f"{path}/{index}")
        found.append(entry)
    if len({(e.entity_type, e.entity_id) for e in found}) != len(found):
        raise MalformedRequest(path)
    return tuple(found)


@dataclass(frozen=True)
class ActionBinding:
    """The exact approved action the guard must find unchanged and current.

    ``action_id`` is an internal orchestration identity. Core's command schema has
    no such field, so it is neither injected into a command nor treated as an alias
    of ``command_id`` or ``idempotency_key``.
    """

    action_id: str
    world_id: str
    environment_id: str
    proposal_id: str
    proposal_revision: str
    plan_id: str
    plan_digest: str
    plan_producer_id: str
    command_type: str
    command_version: int
    target_type: str
    target_id: str
    command_digest: str
    state_basis: tuple[StateRevision, ...]

    @classmethod
    def parse(cls, payload: object) -> ActionBinding:
        text = (
            "action_id",
            "world_id",
            "environment_id",
            "proposal_id",
            "proposal_revision",
            "plan_id",
            "plan_producer_id",
            "command_type",
            "target_type",
            "target_id",
        )
        digests = ("plan_digest", "command_digest")
        keys = {*text, *digests, "command_version", "state_basis"}
        if not isinstance(payload, Mapping) or set(payload) != keys:
            raise MalformedRequest("/")
        for name in text:
            if not ident(payload[name]):
                raise MalformedRequest(f"/{name}")
        for name in digests:
            if not digest(payload[name]):
                raise MalformedRequest(f"/{name}")
        version = payload["command_version"]
        if type(version) is not int or version != 1:
            raise MalformedRequest("/command_version")
        return cls(
            **{name: payload[name] for name in (*text, *digests)},
            command_version=version,
            state_basis=_revisions(payload["state_basis"], "/state_basis"),
        )


@dataclass(frozen=True)
class StateFact:
    """Current canonical state revisions of one world, as read from Core."""

    world_id: str
    environment_id: str
    world_kind: str
    revisions: tuple[StateRevision, ...]

    def well_formed(self) -> bool:
        return (
            ident(self.world_id)
            and ident(self.environment_id)
            and ident(self.world_kind)
            and isinstance(self.revisions, tuple)
            and all(
                isinstance(r, StateRevision) and r.well_formed() for r in self.revisions
            )
        )


@dataclass(frozen=True)
class PolicyFact:
    """Current authorization and policy decision for exactly one action."""

    decision: str
    policy_revision: str
    human_approval_required: bool

    def well_formed(self) -> bool:
        return (
            self.decision in (POLICY_ALLOW, POLICY_DENY)
            and ident(self.policy_revision)
            and isinstance(self.human_approval_required, bool)
        )


@dataclass(frozen=True)
class ApprovalFact:
    approval_id: str
    approver_id: str
    proposer_id: str
    authenticated: bool
    automated: bool
    revoked: bool
    world_id: str
    proposal_id: str
    proposal_revision: str
    plan_id: str
    plan_digest: str
    action_ids: tuple[str, ...]
    approved_at: datetime
    expires_at: datetime

    def well_formed(self) -> bool:
        return (
            all(
                ident(v)
                for v in (
                    self.approval_id,
                    self.approver_id,
                    self.proposer_id,
                    self.world_id,
                    self.proposal_id,
                    self.proposal_revision,
                    self.plan_id,
                )
            )
            and digest(self.plan_digest)
            and all(isinstance(v, bool) for v in (self.authenticated, self.automated))
            and isinstance(self.revoked, bool)
            and isinstance(self.action_ids, tuple)
            and all(ident(a) for a in self.action_ids)
            and utc(self.approved_at)
            and utc(self.expires_at)
        )


@dataclass(frozen=True)
class ValidationFact:
    report_id: str
    origin: str
    validator_id: str
    plan_producer_id: str
    result: str
    world_id: str
    plan_id: str
    plan_digest: str
    state_basis: tuple[StateRevision, ...]

    def well_formed(self) -> bool:
        return (
            all(
                ident(v)
                for v in (
                    self.report_id,
                    self.validator_id,
                    self.plan_producer_id,
                    self.world_id,
                    self.plan_id,
                )
            )
            and self.origin in (INDEPENDENT, SELF_REPORT)
            and self.result in (VALID, INVALID)
            and digest(self.plan_digest)
            and isinstance(self.state_basis, tuple)
            and all(
                isinstance(r, StateRevision) and r.well_formed()
                for r in self.state_basis
            )
        )


@dataclass(frozen=True)
class ReconciliationFact:
    """What the canonical side reports for one earlier, uncertain submission.

    Internal port shape, bound to the exact command identity and content. ``UNKNOWN``
    means the canonical side cannot say; only a terminal Core outcome resolves.
    """

    world_id: str
    command_id: str
    idempotency_key: str
    command_digest: str
    status: str
    outcome_id: str | None

    def well_formed(self) -> bool:
        return (
            all(
                ident(v) for v in (self.world_id, self.command_id, self.idempotency_key)
            )
            and digest(self.command_digest)
            and self.status in (*(s.value for s in SubmitStatus), "UNKNOWN")
            and self.status != SubmitStatus.UNRESOLVED.value
            and (self.outcome_id is None or ident(self.outcome_id))
        )


@dataclass(frozen=True)
class SubmitOutcome:
    status: SubmitStatus
    outcome_id: str | None = None


@dataclass(frozen=True)
class Decision:
    """The result of one revalidation; only ``ALLOWED`` permits a submission."""

    status: Status
    reasons: tuple[Reason, ...]
    action_id: str | None
    world_id: str | None
    command_id: str | None
    correlation_id: str | None
    checked_at: datetime | None
    policy_revision: str | None = None

    @property
    def allowed(self) -> bool:
        return self.status is Status.ALLOWED

    def record(self) -> dict[str, Any]:
        """Safe structured context: identifiers and codes, never a payload value."""
        return {
            "status": self.status.value,
            "reasons": [r.value for r in self.reasons],
            "action_id": self.action_id,
            "world_id": self.world_id,
            "command_id": self.command_id,
            "correlation_id": self.correlation_id,
            "checked_at": None
            if self.checked_at is None
            else as_utc(self.checked_at).isoformat(),
            "policy_revision": self.policy_revision,
        }


@dataclass(frozen=True)
class Submission:
    """``sent`` is true only when this call handed a command to the submitter.

    ``duplicate`` marks a historical, recorded outcome: it grants no permission
    and nothing was sent.
    """

    decision: Decision
    sent: bool
    duplicate: bool = False
    outcome: SubmitOutcome | None = None
    effect_verification: str = NOT_VERIFIED
    next_step: str | None = None
