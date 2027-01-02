"""The effect ledger under restart and duplicate boundaries (WP-AUTO-002).

The guard and workflow are real. A "restart" is a new guard or new activities over
the same in-memory ledger object, and Core is a double. So this is component
evidence only: not durability, TEST-AUTO-RESTART-001 acceptance, real Temporal or a
real Core effect. The PostgreSQL adapter is tested in ``ci/integration``.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from automation import (
    ActionBinding,
    GuardedSubmitter,
    OutcomeState,
    Reason,
    SubmitOutcome,
    SubmitStatus,
    WorkflowState,
)
from automation.effect_ledger import Identity, InMemoryEffectLedger, LedgerEntry
from automation.outcome import EffectRequest
from doubles import NOW, Case, binding_for, build, facts_for
from test_catalog_gate import NARROW
from test_outcome import Script, found
from test_workflow import NOT_FOUND, Flow


class Broken(InMemoryEffectLedger):
    """The real in-memory ledger, with chosen operations failing."""

    def __init__(self, *failing: str) -> None:
        super().__init__()
        self.failing = set(failing)

    def _check(self, name: str) -> None:
        if name in self.failing:
            raise ConnectionError("ledger unavailable")

    def get(self, world_id: str, action_id: str) -> LedgerEntry | None:
        self._check("get")
        return super().get(world_id, action_id)

    def claim(self, binding: ActionBinding, identity: Identity) -> bool:
        self._check("claim")
        return super().claim(binding, identity)

    def record(
        self, binding: ActionBinding, identity: Identity, outcome: SubmitOutcome
    ) -> None:
        self._check("record")
        super().record(binding, identity, outcome)

    def record_verified(self, request: EffectRequest, core_event_id: str) -> None:
        self._check("record_verified")
        super().record_verified(request, core_event_id)


class Crash(BaseException):
    """The process dies: nothing in the guard handles it."""


def guard(case: Case, ledger: InMemoryEffectLedger) -> GuardedSubmitter:
    return GuardedSubmitter(
        case.submitter, case.ports(), effects=Script(NOT_FOUND), ledger=ledger
    )


@pytest.mark.parametrize("name", ["dispatch", "place-hold"])
def test_a_duplicate_in_a_second_process_returns_the_recorded_outcome(
    name: str,
) -> None:
    case, ledger = build(name), InMemoryEffectLedger()
    assert guard(case, ledger).submit(case.binding, case.command, now=NOW).sent
    again = guard(case, ledger).submit(case.binding, case.command, now=NOW)
    assert not again.sent and again.duplicate
    assert again.decision.reasons == (Reason.ALREADY_SUBMITTED,)
    assert again.outcome == SubmitOutcome(SubmitStatus.ACCEPTED, "out-1")
    assert len(case.submitter.sent) == 1


@pytest.mark.parametrize("sent", [False, True], ids=["before-send", "after-send"])
def test_a_crash_around_the_send_leaves_a_claim_that_is_never_resent(
    sent: bool,
) -> None:
    case, ledger = build(), InMemoryEffectLedger()

    def die() -> None:
        raise Crash

    if sent:
        case.submitter.before_return = die
    else:
        case.submitter.submit = lambda _command: die()  # type: ignore[method-assign]
    with pytest.raises(Crash):
        guard(case, ledger).submit(case.binding, case.command, now=NOW)
    case.submitter = type(case.submitter)()  # the replacement's own send list
    replacement = guard(case, ledger)
    for answer in (
        replacement.submit(case.binding, case.command, now=NOW),
        replacement.reconcile(case.binding, case.command, now=NOW),
    ):
        assert not answer.sent and not answer.duplicate and answer.outcome is None
        assert answer.decision.reasons == (Reason.PRIOR_ATTEMPT_UNRESOLVED,)
    assert case.submitter.sent == []


def test_an_ambiguous_response_stays_unresolved_across_processes() -> None:
    case, ledger = build(), InMemoryEffectLedger()
    case.submitter.outcome = TimeoutError("no response")
    first = guard(case, ledger).submit(case.binding, case.command, now=NOW)
    again = guard(case, ledger).submit(case.binding, case.command, now=NOW)
    assert first.outcome == SubmitOutcome(SubmitStatus.UNRESOLVED)
    assert not again.sent and not again.duplicate
    assert again.decision.reasons == (Reason.PRIOR_ATTEMPT_UNRESOLVED,)
    assert len(case.submitter.sent) == 1


def test_concurrent_processes_send_one_action_once() -> None:
    case, ledger = build(), InMemoryEffectLedger()
    together = threading.Barrier(2)
    claim = ledger.claim

    def both_saw_no_entry(*args: Any) -> bool:
        together.wait(30)
        return claim(*args)

    ledger.claim = both_saw_no_entry  # type: ignore[method-assign]
    guards = [guard(case, ledger), guard(case, ledger)]
    with ThreadPoolExecutor(2) as pool:
        answers = list(
            pool.map(lambda g: g.submit(case.binding, case.command, now=NOW), guards)
        )
    assert sorted(a.sent for a in answers) == [False, True]
    assert len(case.submitter.sent) == 1


@pytest.mark.parametrize("field", ["command_id", "idempotency_key"])
def test_another_action_cannot_reuse_a_claimed_identity(field: str) -> None:
    case, ledger = build(), InMemoryEffectLedger()
    assert guard(case, ledger).submit(case.binding, case.command, now=NOW).sent
    other = case.command | {
        "command_id": "66666666-6666-4666-8666-666666666666",
        "idempotency_key": "dispatch-other",
    }
    other[field] = case.command[field]
    binding = binding_for(other, action_id="act-2")
    case.providers.facts.update(facts_for(binding))  # act-2 is itself approved
    answer = guard(case, ledger).submit(binding, other, now=NOW)
    assert not answer.sent and len(case.submitter.sent) == 1
    assert answer.decision.reasons == (Reason.IDENTITY_CONFLICT,)


@pytest.mark.parametrize("operation", ["get", "claim"])
def test_without_the_ledger_nothing_is_sent(operation: str) -> None:
    case = build()
    answer = guard(case, Broken(operation)).submit(case.binding, case.command, now=NOW)
    assert not answer.sent and answer.outcome is None and case.submitter.sent == []
    assert answer.decision.reasons == (Reason.LEDGER_UNAVAILABLE,)


def test_a_lost_outcome_write_still_refuses_a_second_send() -> None:
    case, ledger = build(), Broken("record")
    first = guard(case, ledger).submit(case.binding, case.command, now=NOW)
    again = guard(case, ledger).submit(case.binding, case.command, now=NOW)
    assert first.sent and first.outcome is not None
    assert first.outcome.status is SubmitStatus.ACCEPTED
    assert again.decision.reasons == (Reason.PRIOR_ATTEMPT_UNRESOLVED,)
    assert len(case.submitter.sent) == 1


def test_a_final_outcome_is_never_replaced() -> None:
    case, ledger = build(), InMemoryEffectLedger()
    case.submitter.outcome = SubmitOutcome(SubmitStatus.REJECTED, "out-1")
    guard(case, ledger).submit(case.binding, case.command, now=NOW)
    entry = ledger.get(case.binding.world_id, case.binding.action_id)
    assert entry is not None
    ledger.record(case.binding, entry.identity, SubmitOutcome(SubmitStatus.ACCEPTED))
    ledger.record_verified(
        EffectRequest.from_command(case.binding, case.command), "evt-1"
    )
    assert ledger.get(case.binding.world_id, case.binding.action_id) == entry


def restartable(ledger: InMemoryEffectLedger | None = None) -> Flow:
    """One ledger shared by every set of activities this flow builds."""
    flow = Flow(NARROW)
    flow.ledger = ledger or InMemoryEffectLedger()
    return flow


def entry_of(flow: Flow) -> Any:
    assert flow.ledger is not None
    return flow.ledger.get(flow.case.binding.world_id, flow.case.binding.action_id)


def test_verification_is_recorded_and_a_replacement_sends_nothing() -> None:
    flow = restartable()
    first = flow.run()
    assert first.state is WorkflowState.COMPLETED and flow.sends == 1
    assert entry_of(flow).core_event_id == found(flow.effect).event_id
    again = flow.run(activities=flow.activities())
    assert again.state is WorkflowState.COMPLETED and again.sent is False
    assert flow.sends == 1


def test_a_claim_without_an_outcome_is_verified_after_restart() -> None:
    """Restart after the effect, before anything was recorded or verified."""
    flow = restartable()
    assert flow.ledger is not None and flow.ledger.claim(
        flow.case.binding,
        (
            flow.effect.command_id,
            flow.effect.idempotency_key,
            flow.effect.command_digest,
        ),
    )
    # Core has the effect although this process has sent nothing.
    result = flow.run(activities=flow.activities(core=flow.core))
    assert result.state is WorkflowState.COMPLETED and flow.sends == 0
    assert result.sent is False and entry_of(flow).core_event_id is not None


def test_a_failed_verification_record_does_not_change_the_outcome() -> None:
    flow = restartable(Broken("record_verified"))
    result = flow.run()
    assert result.state is WorkflowState.COMPLETED and flow.sends == 1
    assert entry_of(flow).core_event_id is None


def test_an_unreadable_ledger_ends_unknown_never_as_cleanly_not_sent() -> None:
    flow = restartable(Broken("get"))
    flow.core = Script(NOT_FOUND)
    result = flow.run(activities=flow.activities(core=flow.core))
    assert result.state is WorkflowState.MANUAL_INTERVENTION_REQUIRED
    assert result.outcome is not None
    assert result.outcome.state is OutcomeState.UNKNOWN_VERIFY_REQUIRED
    assert result.sent is False and flow.sends == 0
