"""Revalidation immediately before a protected command submission (FR-AUTO-004).

Every check reads current facts through a port at call time and compares them with
the exact approved action. Absent, unavailable, unknown or malformed facts never
allow; there is no default-allow adapter. Expiry of an approval never replaces
freshness of the state it was based on. The result is a point-in-time decision, not
a permission token and not an atomic cross-service transaction: Core still enforces
revisions atomically when it accepts the command.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, TypeVar

from automation.command import CommandSchema, command_digest, snapshot
from automation.model import (
    INDEPENDENT,
    INVALID,
    POLICY_ALLOW,
    PRIMARY,
    ActionBinding,
    ApprovalFact,
    Decision,
    MalformedRequest,
    PolicyFact,
    Reason,
    StateFact,
    Status,
    ValidationFact,
    as_utc,
    utc,
)

LOG = logging.getLogger("automation.revalidation")
_UNAVAILABLE = frozenset({Reason.PROVIDER_UNAVAILABLE, Reason.PROVIDER_MALFORMED})
T = TypeVar("T")


class StateReader(Protocol):
    def read_state(
        self, world_id: str, environment_id: str, entities: tuple[tuple[str, str], ...]
    ) -> StateFact | None: ...


class PolicyPort(Protocol):
    def evaluate(self, binding: ActionBinding) -> PolicyFact | None: ...


class ApprovalPort(Protocol):
    def find(self, binding: ActionBinding) -> ApprovalFact | None: ...


class ValidatorPort(Protocol):
    def report(self, binding: ActionBinding) -> ValidationFact | None: ...


@dataclass(frozen=True)
class Ports:
    """Providers of current facts; each must be a real adapter or a test double."""

    command_schema: CommandSchema
    state: StateReader
    policy: PolicyPort
    approvals: ApprovalPort
    validator: ValidatorPort


def fetch(call: Callable[[], T | None]) -> tuple[T | None, Reason | None]:
    try:
        return call(), None
    except Exception:
        return None, Reason.PROVIDER_UNAVAILABLE


def make_decision(
    reasons: list[Reason],
    binding: ActionBinding | None,
    command: object,
    now: object,
    policy_revision: str | None = None,
) -> Decision:
    status = Status.ALLOWED
    if reasons:
        unavailable = all(r in _UNAVAILABLE for r in reasons)
        status = Status.UNAVAILABLE if unavailable else Status.DENIED
    fields = command if isinstance(command, Mapping) else {}
    decision = Decision(
        status=status,
        reasons=tuple(dict.fromkeys(reasons)),
        action_id=binding.action_id if binding else None,
        world_id=binding.world_id if binding else None,
        command_id=_text(fields.get("command_id")),
        correlation_id=_text(fields.get("correlation_id")),
        checked_at=as_utc(now) if isinstance(now, datetime) and utc(now) else None,
        policy_revision=policy_revision if not reasons else None,
    )
    LOG.info(json.dumps(decision.record(), sort_keys=True))
    return decision


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and len(value) <= 256 else None


def _command_reasons(
    binding: ActionBinding, command: Mapping[str, Any]
) -> list[Reason]:
    found: list[Reason] = []
    target = command["target"]
    if (
        command["command_type"] != binding.command_type
        or command["command_version"] != binding.command_version
        or target["entity_type"] != binding.target_type
        or target["entity_id"] != binding.target_id
    ):
        found.append(Reason.COMMAND_MISMATCH)
    if command["world_id"] != binding.world_id:
        found.append(Reason.WORLD_MISMATCH)
    if command_digest(command) != binding.command_digest:
        found.append(Reason.PAYLOAD_MISMATCH)
    if not any(
        (r.entity_type, r.entity_id) == (binding.target_type, binding.target_id)
        for r in binding.state_basis
    ):
        found.append(Reason.BASIS_MISSING_TARGET)
    return found


def _state_reasons(
    binding: ActionBinding, command: Mapping[str, Any], fact: StateFact, now: datetime
) -> list[Reason]:
    if not isinstance(fact, StateFact) or not fact.well_formed():
        return [Reason.PROVIDER_MALFORMED]
    found: list[Reason] = []
    if fact.world_id != binding.world_id:
        found.append(Reason.WORLD_MISMATCH)
    if fact.environment_id != binding.environment_id:
        found.append(Reason.ENVIRONMENT_MISMATCH)
    if fact.world_kind != PRIMARY:
        found.append(Reason.WORLD_NOT_PRIMARY)
    current = {(r.entity_type, r.entity_id): r.revision for r in fact.revisions}
    if len(current) != len(fact.revisions):
        return [Reason.PROVIDER_MALFORMED]
    for item in binding.state_basis:
        seen = current.get((item.entity_type, item.entity_id))
        if seen is None:
            return [Reason.PROVIDER_UNAVAILABLE]
        if seen != item.revision:
            found.append(Reason.STATE_STALE)
    found.extend(_precondition(binding, command, current, now))
    return found


def _precondition(
    binding: ActionBinding,
    command: Mapping[str, Any],
    current: Mapping[tuple[str, str], str],
    now: datetime,
) -> list[Reason]:
    """The command's own freshness fields, checked against current facts."""
    expected = command["expected"]
    revision = expected.get("expected_revision")
    if revision is not None:
        seen = current.get((binding.target_type, binding.target_id))
        return [] if seen == revision else [Reason.PRECONDITION_STALE]
    observed = expected.get("observed_at")
    window = expected.get("max_age_seconds")
    if observed is None or window is None:
        return [Reason.PRECONDITION_UNVERIFIABLE]
    try:
        stamp = datetime.fromisoformat(observed)
    except ValueError:
        return [Reason.PRECONDITION_UNVERIFIABLE]
    if not utc(stamp):
        return [Reason.PRECONDITION_UNVERIFIABLE]
    age = (now - stamp).total_seconds()
    return [] if 0 <= age <= window else [Reason.PRECONDITION_STALE]


def _approval_reasons(
    binding: ActionBinding, fact: ApprovalFact, now: datetime
) -> list[Reason]:
    if not isinstance(fact, ApprovalFact) or not fact.well_formed():
        return [Reason.PROVIDER_MALFORMED]
    found: list[Reason] = []
    if fact.revoked or not fact.authenticated or fact.automated:
        found.append(Reason.APPROVAL_INVALID)
    if (
        (fact.world_id, fact.proposal_id, fact.proposal_revision)
        != (binding.world_id, binding.proposal_id, binding.proposal_revision)
        or (fact.plan_id, fact.plan_digest) != (binding.plan_id, binding.plan_digest)
        or binding.action_id not in fact.action_ids
    ):
        found.append(Reason.APPROVAL_BINDING_MISMATCH)
    if fact.approver_id == fact.proposer_id:
        found.append(Reason.SELF_APPROVAL)
    if now < fact.approved_at:
        found.append(Reason.APPROVAL_NOT_YET_VALID)
    if now >= fact.expires_at:
        found.append(Reason.APPROVAL_EXPIRED)
    return found


def _validation_reasons(binding: ActionBinding, fact: ValidationFact) -> list[Reason]:
    if not isinstance(fact, ValidationFact) or not fact.well_formed():
        return [Reason.PROVIDER_MALFORMED]
    found: list[Reason] = []
    if (fact.world_id, fact.plan_id, fact.plan_digest) != (
        binding.world_id,
        binding.plan_id,
        binding.plan_digest,
    ) or set(fact.state_basis) != set(binding.state_basis):
        found.append(Reason.VALIDATION_BINDING_MISMATCH)
    if fact.result == INVALID:
        found.append(Reason.VALIDATION_NOT_VALID)
    if (
        fact.origin != INDEPENDENT
        or fact.validator_id == binding.plan_producer_id
        or fact.plan_producer_id != binding.plan_producer_id
    ):
        found.append(Reason.VALIDATION_NOT_INDEPENDENT)
    return found


def revalidate(
    binding: ActionBinding, command: object, ports: Ports, *, now: datetime
) -> Decision:
    """Decide, from current facts only, whether this exact command may be sent now.

    Checks run in a fixed order and stop at the first failing group, so a provider is
    never consulted about a request that already failed an earlier check.
    """
    if not utc(now):
        return make_decision([Reason.CLOCK_INVALID], binding, command, None)
    command = snapshot(command)  # read the caller's object exactly once
    if not isinstance(command, Mapping) or ports.command_schema.violations(command):
        return make_decision([Reason.COMMAND_SCHEMA_INVALID], binding, command, now)
    if reasons := _command_reasons(binding, command):
        return make_decision(reasons, binding, command, now)

    entities = tuple((r.entity_type, r.entity_id) for r in binding.state_basis)
    state, failure = fetch(
        lambda: ports.state.read_state(
            binding.world_id, binding.environment_id, entities
        )
    )
    if state is None:
        return make_decision(
            [failure or Reason.PROVIDER_UNAVAILABLE], binding, command, now
        )
    if reasons := _state_reasons(binding, command, state, now):
        return make_decision(reasons, binding, command, now)

    policy, failure = fetch(lambda: ports.policy.evaluate(binding))
    if policy is None:
        return make_decision(
            [failure or Reason.PROVIDER_UNAVAILABLE], binding, command, now
        )
    if not isinstance(policy, PolicyFact) or not policy.well_formed():
        return make_decision([Reason.PROVIDER_MALFORMED], binding, command, now)
    if policy.decision != POLICY_ALLOW:
        return make_decision([Reason.POLICY_DENIED], binding, command, now)

    if policy.human_approval_required:
        approval, failure = fetch(lambda: ports.approvals.find(binding))
        if approval is None:
            reason = failure or Reason.APPROVAL_MISSING
            return make_decision([reason], binding, command, now)
        if reasons := _approval_reasons(binding, approval, now):
            return make_decision(reasons, binding, command, now)

    report, failure = fetch(lambda: ports.validator.report(binding))
    if report is None:
        return make_decision(
            [failure or Reason.VALIDATION_MISSING], binding, command, now
        )
    if reasons := _validation_reasons(binding, report):
        return make_decision(reasons, binding, command, now)
    return make_decision([], binding, command, now, policy.policy_revision)


def revalidation_activity(
    payload: object, ports: Ports, *, now: datetime
) -> dict[str, Any]:
    """Activity entry point: ``{"binding": {...}, "command": {...}}`` in, record out.

    The caller owns the clock (an explicit UTC instant) so a deterministic workflow
    never reads wall-clock time through this boundary.
    """
    command: object = None
    try:
        if not isinstance(payload, Mapping) or set(payload) != {"binding", "command"}:
            raise MalformedRequest("/")
        command = snapshot(payload["command"])
        binding = ActionBinding.parse(payload["binding"])
    except MalformedRequest:
        return make_decision([Reason.MALFORMED_REQUEST], None, command, now).record()
    return revalidate(binding, command, ports, now=now).record()
