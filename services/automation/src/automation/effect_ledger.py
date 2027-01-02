"""Automation's record of what it claimed to send and what it saw verified (WP-AUTO-002).

A claim is made before a send and is never removed, so a claimed action is not sent
again. It is Automation's own memory of its attempts, not canonical manufacturing
state: it proves neither that Core received a command nor that nothing did.
``InMemoryEffectLedger`` lasts as long as its process;
``automation.effect_ledger_store`` holds the durable one.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from typing import Protocol

from automation.model import ActionBinding, SubmitOutcome, SubmitStatus
from automation.outcome import EffectRequest

#: ``(command_id, idempotency_key, command_digest)``
Identity = tuple[str, str, str]
#: States a later answer may still replace; every other recorded outcome is final.
OPEN = (None, SubmitStatus.UNRESOLVED)


@dataclass(frozen=True)
class LedgerEntry:
    """One claimed action. ``outcome`` is ``None`` while nothing has been recorded,
    which after a crash means the command may or may not have been sent."""

    environment_id: str
    identity: Identity
    outcome: SubmitOutcome | None = None
    core_event_id: str | None = None


class EffectLedger(Protocol):
    """Every method raises when the ledger cannot answer; that never permits a send."""

    def get(self, world_id: str, action_id: str) -> LedgerEntry | None: ...

    def claim(self, binding: ActionBinding, identity: Identity) -> bool:
        """``True`` only for the one caller that reserved the action. ``False`` when
        the action, its ``command_id`` or its idempotency key is already taken."""
        ...

    def record(
        self, binding: ActionBinding, identity: Identity, outcome: SubmitOutcome
    ) -> None:
        """Note Core's answer on this exact claim; a final answer is never replaced."""
        ...

    def record_verified(self, request: EffectRequest, core_event_id: str) -> None:
        """Note the verified Core event on this exact claim, if there is one."""
        ...


class InMemoryEffectLedger:
    """Process-local ledger: it does not survive a restart."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._actions: dict[tuple[str, str], LedgerEntry] = {}
        self._taken: set[tuple[str, str, str]] = set()

    def get(self, world_id: str, action_id: str) -> LedgerEntry | None:
        with self._lock:
            return self._actions.get((world_id, action_id))

    def claim(self, binding: ActionBinding, identity: Identity) -> bool:
        action = (binding.world_id, binding.action_id)
        names = {
            (binding.world_id, "command_id", identity[0]),
            (binding.world_id, "idempotency_key", identity[1]),
        }
        with self._lock:
            if action in self._actions or self._taken & names:
                return False
            self._taken |= names
            self._actions[action] = LedgerEntry(binding.environment_id, identity)
        return True

    def record(
        self, binding: ActionBinding, identity: Identity, outcome: SubmitOutcome
    ) -> None:
        action = (binding.world_id, binding.action_id)
        with self._lock:
            entry = self._actions.get(action)
            if (
                entry is None
                or (entry.environment_id, entry.identity)
                != (binding.environment_id, identity)
                or (entry.outcome and entry.outcome.status) not in OPEN
            ):
                return
            self._actions[action] = replace(entry, outcome=outcome)

    def record_verified(self, request: EffectRequest, core_event_id: str) -> None:
        action = (request.world_id, request.action_id)
        identity = (
            request.command_id,
            request.idempotency_key,
            request.command_digest,
        )
        with self._lock:
            entry = self._actions.get(action)
            if entry is None or entry.identity != identity or entry.core_event_id:
                return
            outcome = entry.outcome
            if outcome is None or outcome.status is SubmitStatus.UNRESOLVED:
                outcome = SubmitOutcome(SubmitStatus.ACCEPTED)
            elif outcome.status is not SubmitStatus.ACCEPTED:
                return  # a contradiction is not overwritten
            self._actions[action] = replace(
                entry, outcome=outcome, core_event_id=core_event_id
            )


__all__ = [
    "OPEN",
    "EffectLedger",
    "Identity",
    "InMemoryEffectLedger",
    "LedgerEntry",
]
