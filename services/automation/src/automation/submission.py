"""Guarded command submission: revalidate, then send the unchanged command once.

``GuardedSubmitter`` is the only way this package sends a command. It copies the
caller's command once, up front; identity, schema, every provider check and the send
all use that one snapshot, so nothing a caller or a provider changes afterwards can
reach Core. It reads current facts again for EVERY attempt, keeps no permission
token, and never mints or changes an identity.

For a command type with a published Core effect, ``CoreEffectPort`` is read before the
send: a matching event is recorded as ACCEPTED and nothing is sent, only NOT_FOUND
permits the send, and any other answer, including a missing or unusable reader,
refuses it as unknown.

Timeout or an unknown response is UNRESOLVED, never success, and it is never
resolved by asking again: the action stays blocked until ``reconcile`` obtains a
terminal Core outcome that is bound to the exact command identity and content. A
resolved outcome is only recorded; nothing is re-sent. ACCEPTED means Core durably
accepted the command, never a verified effect.
"""

from __future__ import annotations

import copy
import json
import logging
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Protocol

from automation.command import command_digest, snapshot
from automation.effect_ledger import (
    EffectLedger,
    Identity,
    InMemoryEffectLedger,
    LedgerEntry,
)
from automation.model import (
    NOT_VERIFIED,
    ActionBinding,
    MalformedRequest,
    Reason,
    ReconciliationFact,
    Submission,
    SubmitOutcome,
    SubmitStatus,
)
from automation.outcome import (
    EXPECTED_EFFECTS,
    CoreEffectPort,
    EffectRequest,
    OutcomeReason,
    prior_effect,
)
from automation.revalidation import Ports, fetch, make_decision, revalidate

LOG = logging.getLogger("automation.submission")
_TERMINAL = {SubmitStatus.ACCEPTED, SubmitStatus.REJECTED, SubmitStatus.CONFLICT}
_LOOKUP = "LOOKUP_CANONICAL_EFFECT"
_PRIOR_EFFECT_REFUSALS = {
    OutcomeReason.CORE_EFFECT_UNAVAILABLE: Reason.PRIOR_EFFECT_UNAVAILABLE,
    OutcomeReason.CORE_EFFECT_MALFORMED: Reason.PRIOR_EFFECT_MALFORMED,
    OutcomeReason.EFFECT_IDENTITY_MISMATCH: Reason.PRIOR_EFFECT_MISMATCH,
}


class CommandSubmitter(Protocol):
    """Sends one validated Core command; a real adapter needs real bindings."""

    def submit(self, command: Mapping[str, Any]) -> SubmitOutcome: ...


class ReconciliationPort(Protocol):
    """Looks up the canonical outcome of one earlier submission by its identity."""

    def lookup(
        self, binding: ActionBinding, command_id: str, idempotency_key: str
    ) -> ReconciliationFact | None: ...


def _terminal(outcome: SubmitOutcome | None) -> bool:
    return outcome is not None and outcome.status in _TERMINAL


def _same(entry: LedgerEntry, binding: ActionBinding, identity: Identity) -> bool:
    return (entry.environment_id, entry.identity) == (binding.environment_id, identity)


def _blocked(entry: LedgerEntry, binding: ActionBinding, identity: Identity) -> Reason:
    """Why an action that already has an entry may not be sent again."""
    if not _same(entry, binding, identity):
        return Reason.IDENTITY_CONFLICT
    if _terminal(entry.outcome):
        return Reason.ALREADY_SUBMITTED
    return Reason.PRIOR_ATTEMPT_UNRESOLVED


def _identity(command: object) -> Identity | None:
    if not isinstance(command, Mapping):
        return None
    command_id, key = command.get("command_id"), command.get("idempotency_key")
    if not isinstance(command_id, str) or not isinstance(key, str):
        return None
    return command_id, key, command_digest(command)


class GuardedSubmitter:
    """The effect ledger plus the revalidation guard.

    The default ledger is process-local. A durable one makes a restarted or second
    process refuse an action any earlier one claimed, including a claim whose send
    may never have happened: that action is not sent, only verified or left to a
    person.
    """

    def __init__(
        self,
        submitter: CommandSubmitter,
        ports: Ports,
        reconciler: ReconciliationPort | None = None,
        effects: CoreEffectPort | None = None,
        ledger: EffectLedger | None = None,
    ) -> None:
        self._submitter = submitter
        self._ports = ports
        self._reconciler = reconciler
        self._effects = effects
        self._ledger = InMemoryEffectLedger() if ledger is None else ledger

    def submit(
        self, binding: ActionBinding, command: Mapping[str, Any], *, now: datetime
    ) -> Submission:
        """Send ``command`` only if no prior effect is seen and revalidation allows it."""
        content = snapshot(command)
        identity = _identity(content)
        if identity is not None:
            try:
                entry = self._entry(binding)
            except Exception:
                return self._unavailable(binding, content, now)
            if entry is not None:
                reason = _blocked(entry, binding, identity)
                return self._refused(reason, binding, content, now, entry.outcome)
        # Before revalidation: an effect that already happened has moved the state on.
        checkable = binding.command_type in EXPECTED_EFFECTS
        request = _effect_request(binding, content) if checkable else None
        if request is not None and identity is not None:
            seen = self._prior(binding, identity, request, content, now)
            if seen is not None:
                return seen
        decision = revalidate(binding, content, self._ports, now=now)
        if not decision.allowed or identity is None or not isinstance(content, Mapping):
            return Submission(decision, sent=False)
        if checkable and request is None:  # nothing to look up with: never send blind
            return self._refused(Reason.MALFORMED_REQUEST, binding, content, now)
        if (denied := self._claim(binding, identity, content, now)) is not None:
            return denied
        outcome = self._send(content)
        self._record(binding, identity, outcome)
        LOG.info(
            json.dumps(
                {
                    "action_id": binding.action_id,
                    "command_id": identity[0],
                    "outcome": outcome.status.value,
                    "effect_verification": NOT_VERIFIED,
                },
                sort_keys=True,
            )
        )
        return Submission(
            decision, sent=True, outcome=outcome, next_step=_next(outcome)
        )

    def _prior(
        self,
        binding: ActionBinding,
        identity: Identity,
        request: EffectRequest,
        content: object,
        now: datetime,
    ) -> Submission | None:
        """``None`` only when Core says NOT_FOUND; otherwise the refusal to return."""
        seen = prior_effect(request, self._effects)
        if seen is OutcomeReason.CORE_EFFECT_NOT_FOUND:
            return None
        if seen is not None:
            reason = _PRIOR_EFFECT_REFUSALS[seen]
            return self._refused(reason, binding, content, now)
        if (denied := self._claim(binding, identity, content, now)) is not None:
            return denied
        outcome = SubmitOutcome(SubmitStatus.ACCEPTED)  # the event proves the commit
        self._record(binding, identity, outcome)
        return self._refused(Reason.ALREADY_SUBMITTED, binding, content, now, outcome)

    def reconcile(
        self, binding: ActionBinding, command: Mapping[str, Any], *, now: datetime
    ) -> Submission:
        """Resolve an UNRESOLVED action from a canonical, identity-bound outcome.

        Only a terminal Core outcome resolves it, and it is then recorded without any
        send. Nothing else unlocks the action: not a caller flag, not fresh state.
        """
        content = snapshot(command)
        identity = _identity(content)
        if identity is None:
            return self._refused(Reason.MALFORMED_REQUEST, binding, content, now)
        try:
            entry = self._entry(binding)
        except Exception:
            return self._unavailable(binding, content, now)
        if entry is None:
            return self._refused(Reason.NO_PRIOR_ATTEMPT, binding, content, now)
        if (
            not _same(entry, binding, identity)
            or entry.outcome is None
            or entry.outcome.status is not SubmitStatus.UNRESOLVED
        ):
            reason = _blocked(entry, binding, identity)
            return self._refused(reason, binding, content, now, entry.outcome)
        reconciler = self._reconciler
        if reconciler is None:
            return self._refused(Reason.PROVIDER_UNAVAILABLE, binding, content, now)
        fact, failure = fetch(
            lambda: reconciler.lookup(binding, identity[0], identity[1])
        )
        if fact is None:
            reason = failure or Reason.PROVIDER_UNAVAILABLE
            return self._refused(reason, binding, content, now)
        if not fact.well_formed():
            return self._refused(Reason.PROVIDER_MALFORMED, binding, content, now)
        bound = (
            fact.world_id,
            fact.command_id,
            fact.idempotency_key,
            fact.command_digest,
        )
        if bound != (binding.world_id, *identity):
            return self._refused(Reason.RECONCILIATION_MISMATCH, binding, content, now)
        if fact.status == "UNKNOWN":
            return self._refused(
                Reason.RECONCILIATION_UNRESOLVED, binding, content, now
            )
        outcome = SubmitOutcome(SubmitStatus(fact.status), fact.outcome_id)
        try:
            self._ledger.record(binding, identity, outcome)
        except Exception:
            return self._unavailable(binding, content, now)
        return self._refused(Reason.ALREADY_SUBMITTED, binding, content, now, outcome)

    def _refused(
        self,
        reason: Reason,
        binding: ActionBinding,
        content: object,
        now: datetime,
        outcome: SubmitOutcome | None = None,
    ) -> Submission:
        decision = make_decision([reason], binding, content, now)
        return Submission(
            decision,
            sent=False,
            duplicate=_terminal(outcome),
            outcome=outcome,
            next_step=_LOOKUP if reason is Reason.PRIOR_ATTEMPT_UNRESOLVED else None,
        )

    def _entry(self, binding: ActionBinding) -> LedgerEntry | None:
        entry = self._ledger.get(binding.world_id, binding.action_id)
        if entry is not None and not isinstance(entry, LedgerEntry):
            raise TypeError("the ledger answered with something else")
        return entry

    def _unavailable(
        self, binding: ActionBinding, content: object, now: datetime
    ) -> Submission:
        """An earlier process may have sent it, so this is not a clean "not sent"."""
        return self._refused(Reason.LEDGER_UNAVAILABLE, binding, content, now)

    def _claim(
        self,
        binding: ActionBinding,
        identity: Identity,
        content: object,
        now: datetime,
    ) -> Submission | None:
        """Reserve the action for one send; ``None`` only for the caller that did."""
        try:
            if self._ledger.claim(binding, identity) is True:
                return None
            entry = self._entry(binding)
        except Exception:
            return self._unavailable(binding, content, now)
        if entry is None:  # another action holds the command id or key
            return self._refused(Reason.IDENTITY_CONFLICT, binding, content, now)
        reason = _blocked(entry, binding, identity)
        return self._refused(reason, binding, content, now, entry.outcome)

    def _record(
        self, binding: ActionBinding, identity: Identity, outcome: SubmitOutcome
    ) -> None:
        """A lost write leaves the claim open, which still refuses another send."""
        try:
            self._ledger.record(binding, identity, outcome)
        except Exception:
            LOG.warning("effect ledger write failed: action_id=%s", binding.action_id)

    def _send(self, content: Mapping[str, Any]) -> SubmitOutcome:
        try:
            outcome = self._submitter.submit(copy.deepcopy(dict(content)))
        except Exception:
            return SubmitOutcome(SubmitStatus.UNRESOLVED)
        if not isinstance(outcome, SubmitOutcome) or not isinstance(
            outcome.status, SubmitStatus
        ):
            return SubmitOutcome(SubmitStatus.UNRESOLVED)
        return outcome


def _effect_request(binding: ActionBinding, content: object) -> EffectRequest | None:
    """From the approved binding and command snapshot only; ``None`` if they differ."""
    if not isinstance(content, Mapping):
        return None
    try:
        return EffectRequest.from_command(binding, content)
    except MalformedRequest:
        return None


def _next(outcome: SubmitOutcome) -> str | None:
    if outcome.status is SubmitStatus.ACCEPTED:
        return "VERIFY_CANONICAL_EFFECT"
    return _LOOKUP if outcome.status is SubmitStatus.UNRESOLVED else None


__all__ = ["CommandSubmitter", "GuardedSubmitter", "ReconciliationPort", "Submission"]
