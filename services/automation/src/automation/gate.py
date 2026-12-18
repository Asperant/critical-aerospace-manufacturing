"""Authorization gate: what ``HITL-AUTHORITY`` says about one catalogued action.

FR-AUTO-012: only an action in the ``ActionCatalog`` is considered; anything else is
not supported. FR-AUTO-013: Automation never authorizes an action that needs an
external approval. The gate cannot grant one: it reports ``APPROVAL_REQUIRED`` and
the guard (``revalidation``) then needs a real, human, non-self approval fact.

The authority level, decision and flags come only from ``AuthorityPolicy``. The
requester supplies no authority claim: the policy's trusted facts (state freshness,
variant, trigger fact and the other Level 2 gates) come from a ``PolicyContextPort``
that the deployment must back with canonical facts. This package ships no such
provider, so nothing is ever allowed by default.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from cap_authority_policy import (
    Decision,
    EvaluationContext,
    PolicyResult,
)

from automation.catalog import DEFAULT_CATALOG, ActionCatalog, CatalogEntry
from automation.model import POLICY_ALLOW, POLICY_DENY, ActionBinding, PolicyFact, ident

LOG = logging.getLogger("automation.gate")
_GATES = (
    "scope_bounded",
    "validation_deterministic",
    "state_fresh",
    "preconditions_explicit",
    "impact_acceptable",
    "policy_preapproved",
    "auditable",
    "trigger_fact_verified",
)


class GateStatus(StrEnum):
    PERMITTED = "PERMITTED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    DENIED = "DENIED"


class GateReason(StrEnum):
    """Gate-level reasons; a policy denial keeps the policy's own reason code."""

    NOT_SUPPORTED = "NOT_SUPPORTED"
    CONTEXT_MALFORMED = "CONTEXT_MALFORMED"
    POLICY_UNAVAILABLE = "POLICY_UNAVAILABLE"
    POLICY_MALFORMED = "POLICY_MALFORMED"
    POLICY_INCONSISTENT = "POLICY_INCONSISTENT"
    BREAK_GLASS_NOT_AUTOMATABLE = "BREAK_GLASS_NOT_AUTOMATABLE"
    DUAL_APPROVAL_UNSUPPORTED = "DUAL_APPROVAL_UNSUPPORTED"


@dataclass(frozen=True)
class PolicyContext:
    """Trusted facts for one evaluation, from a provider and never from the requester."""

    policy_version: str
    world_type: str
    variant: str | None
    scope_bounded: bool
    validation_deterministic: bool
    state_fresh: bool
    preconditions_explicit: bool
    impact_acceptable: bool
    policy_preapproved: bool
    auditable: bool
    trigger_fact_verified: bool

    def well_formed(self) -> bool:
        return (
            ident(self.policy_version)
            and ident(self.world_type)
            and (self.variant is None or ident(self.variant))
            and all(type(getattr(self, gate)) is bool for gate in _GATES)
        )


class PolicyEvaluator(Protocol):
    """The ``AuthorityPolicy.evaluate`` surface; the real policy is the default."""

    def evaluate(
        self, context: EvaluationContext | Mapping[str, object]
    ) -> PolicyResult: ...


class PolicyContextPort(Protocol):
    def context(self, binding: ActionBinding) -> PolicyContext | None: ...


@dataclass(frozen=True)
class GateDecision:
    status: GateStatus
    reason: str
    action_id: str | None = None
    policy_id: str | None = None
    policy_version: str | None = None
    authority_level: str | None = None
    decision: str | None = None
    dual_approval_required: bool = False


def _denied(reason: str, action_id: str | None = None) -> GateDecision:
    return GateDecision(GateStatus.DENIED, reason, action_id)


class ActionGate:
    """Classifies one action through the catalog and the policy; it executes nothing."""

    def __init__(
        self, policy: PolicyEvaluator, catalog: ActionCatalog = DEFAULT_CATALOG
    ) -> None:
        self._policy = policy
        self._catalog = catalog

    def decide(self, binding: ActionBinding, context: PolicyContext) -> GateDecision:
        entry = self._catalog.for_command(binding.command_type, binding.command_version)
        if entry is None:
            return _denied(GateReason.NOT_SUPPORTED)
        if not isinstance(context, PolicyContext) or not context.well_formed():
            return _denied(GateReason.CONTEXT_MALFORMED, entry.action_id)
        try:
            result = self._policy.evaluate(_evaluation(entry, binding, context))
        except Exception:
            return _denied(GateReason.POLICY_UNAVAILABLE, entry.action_id)
        return _classify(entry, context, result)


def _evaluation(
    entry: CatalogEntry, binding: ActionBinding, context: PolicyContext
) -> dict[str, object]:
    """The policy's exact context fields; the action identity comes from the catalog."""
    return {
        "action_id": entry.action_id,
        "action_version": entry.action_version,
        "policy_version": context.policy_version,
        "world_id": binding.world_id,
        "world_type": context.world_type,
        "variant": context.variant,
        **{gate: getattr(context, gate) for gate in _GATES},
    }


def _classify(
    entry: CatalogEntry, context: PolicyContext, result: object
) -> GateDecision:
    if not isinstance(result, PolicyResult) or not isinstance(
        result.decision, Decision
    ):
        return _denied(GateReason.POLICY_MALFORMED, entry.action_id)
    if result.decision is Decision.DENIED:
        return _denied(str(result.reason_code), entry.action_id)
    if (
        result.action_id != entry.action_id
        or result.policy_version != context.policy_version
    ):
        return _denied(GateReason.POLICY_INCONSISTENT, entry.action_id)
    level = None if result.authority_level is None else str(result.authority_level)

    def decided(status: GateStatus) -> GateDecision:
        return GateDecision(
            status,
            str(result.reason_code),
            entry.action_id,
            result.policy_id,
            result.policy_version,
            level,
            result.decision.value,
            result.dual_approval_required,
        )

    flags = (result.hard_human_required, result.dual_approval_required)
    if result.decision is Decision.AUTO_ALLOWED:
        if any(flags):
            return _denied(GateReason.POLICY_INCONSISTENT, entry.action_id)
        return decided(GateStatus.PERMITTED)
    if result.decision is Decision.HUMAN_REQUIRED:
        if result.dual_approval_required:
            return _denied(GateReason.POLICY_INCONSISTENT, entry.action_id)
        return decided(GateStatus.APPROVAL_REQUIRED)
    if result.decision is Decision.DUAL_APPROVAL_REQUIRED:
        if not result.dual_approval_required:
            return _denied(GateReason.POLICY_INCONSISTENT, entry.action_id)
        return decided(GateStatus.APPROVAL_REQUIRED)
    return _denied(GateReason.BREAK_GLASS_NOT_AUTOMATABLE, entry.action_id)


class GatePolicyPort:
    """Puts the gate on the guard's ``PolicyPort``; the only policy source it uses.

    Dual approval is denied here: the guard checks one approval fact, so allowing it
    would let a single approval stand for two.
    """

    def __init__(self, gate: ActionGate, contexts: PolicyContextPort) -> None:
        self._gate = gate
        self._contexts = contexts

    def evaluate(self, binding: ActionBinding) -> PolicyFact | None:
        context = self._contexts.context(binding)
        if context is None:
            return None
        decision = self._gate.decide(binding, context)
        revision = decision.policy_version or context.policy_version
        if decision.status is GateStatus.APPROVAL_REQUIRED and (
            decision.dual_approval_required
        ):
            decision = GateDecision(
                GateStatus.DENIED,
                GateReason.DUAL_APPROVAL_UNSUPPORTED,
                decision.action_id,
                decision.policy_id,
                decision.policy_version,
                decision.authority_level,
                decision.decision,
                True,
            )
        LOG.info(
            json.dumps(
                {
                    "action_id": binding.action_id,
                    "catalog_action": decision.action_id,
                    "status": decision.status.value,
                    "reason": decision.reason,
                    "policy_version": decision.policy_version,
                },
                sort_keys=True,
            )
        )
        allowed = decision.status is not GateStatus.DENIED
        return PolicyFact(
            POLICY_ALLOW if allowed else POLICY_DENY,
            revision,
            decision.status is GateStatus.APPROVAL_REQUIRED,
        )
