"""Verified-effect check before (re-)issue (WP-AUTO-002), over test doubles.

The guard and workflow are real; Core's event lookup is a double, so this is not
Core, Temporal or restart acceptance evidence.
"""

from __future__ import annotations

from typing import Any

import pytest
from automation import (
    CoreEffectFact,
    GuardedSubmitter,
    OutcomeReason,
    OutcomeState,
    Reason,
    Status,
    SubmitStatus,
    WorkflowState,
)
from automation.outcome import EffectRequest, prior_effect
from doubles import NOW, Case, build
from test_catalog_gate import NARROW
from test_outcome import Script, found
from test_workflow import NOT_FOUND, Flow


def request_for(case: Case) -> EffectRequest:
    return EffectRequest.from_command(case.binding, case.command)


def guarded(case: Case, core: Script) -> GuardedSubmitter:
    return GuardedSubmitter(case.submitter, case.ports(), effects=core)


def test_a_prior_effect_is_never_sent_even_after_state_moved_on() -> None:
    case = build("place-hold")
    core = Script(found(request_for(case)))
    case.moved_on()  # revalidation would deny; the effect still already happened
    guard = guarded(case, core)
    first = guard.submit(case.binding, case.command, now=NOW)
    again = guard.submit(case.binding, case.command, now=NOW)
    for answer in (first, again):
        assert not answer.sent and answer.duplicate
        assert answer.decision.reasons == (Reason.ALREADY_SUBMITTED,)
        assert answer.outcome is not None
        assert answer.outcome.status is SubmitStatus.ACCEPTED
    assert case.submitter.sent == [] and core.calls == 1


def test_not_found_sends_the_unchanged_command_once() -> None:
    case = build("place-hold")
    core = Script(NOT_FOUND)
    answer = guarded(case, core).submit(case.binding, case.command, now=NOW)
    assert answer.sent and case.submitter.sent == [case.command] and core.calls == 1


UNUSABLE: list[tuple[Any, Reason]] = [
    (None, Reason.PRIOR_EFFECT_UNAVAILABLE),
    (TimeoutError("no answer"), Reason.PRIOR_EFFECT_UNAVAILABLE),
    ("NOT_FOUND", Reason.PRIOR_EFFECT_MALFORMED),
    (CoreEffectFact("FOUND"), Reason.PRIOR_EFFECT_MALFORMED),
    (CoreEffectFact("NOT_FOUND", event_id="evt-1"), Reason.PRIOR_EFFECT_MALFORMED),
]
OTHER_IDENTITY: list[dict[str, Any]] = [
    {"world_id": "other"},
    {"causation_id": "other"},
    {"event_type": "production.other"},
    {"schema_version": 99},
    {"aggregate_type": "Machine"},
    {"aggregate_id": "other"},
    {"lot_id": "other"},
    {"material_hold_id": "other"},
    {"reason": "other"},
    {"command_id": "other"},
    {"idempotency_key": "other"},
    {"command_digest": "sha256:" + "b" * 64},
    {"command_type": "DispatchLot"},
]
IDENTITY_FIELDS = ("command_id", "idempotency_key", "command_digest", "command_type")
# The same command_id and event, but not provably the same command body.
FALSE_MATCHES: list[tuple[dict[str, Any], OutcomeReason]] = [
    *(({name: None}, OutcomeReason.CORE_EFFECT_MALFORMED) for name in IDENTITY_FIELDS),
    ({"command_digest": "b" * 64}, OutcomeReason.CORE_EFFECT_MALFORMED),
    ({"idempotency_key": "other"}, OutcomeReason.EFFECT_IDENTITY_MISMATCH),
    (
        {"command_digest": "sha256:" + "b" * 64},
        OutcomeReason.EFFECT_IDENTITY_MISMATCH,
    ),
]


@pytest.mark.parametrize(("answer", "reason"), UNUSABLE)
def test_an_unusable_lookup_sends_nothing(answer: Any, reason: Reason) -> None:
    case = build("place-hold")
    result = guarded(case, Script(answer)).submit(case.binding, case.command, now=NOW)
    assert not result.sent and not result.duplicate and result.outcome is None
    assert result.decision.status is not Status.ALLOWED
    assert result.decision.reasons == (reason,) and case.submitter.sent == []


@pytest.mark.parametrize("change", OTHER_IDENTITY)
def test_another_identity_sends_nothing(change: dict[str, Any]) -> None:
    case = build("place-hold")
    core = Script(found(request_for(case), **change))
    result = guarded(case, core).submit(case.binding, case.command, now=NOW)
    assert not result.sent and result.outcome is None
    assert result.decision.reasons == (Reason.PRIOR_EFFECT_MISMATCH,)
    assert case.submitter.sent == []


@pytest.mark.parametrize("reader", [None, object()], ids=["absent", "no-find"])
def test_without_a_usable_reader_nothing_is_sent(reader: Any) -> None:
    case = build("place-hold")
    guard = GuardedSubmitter(case.submitter, case.ports(), effects=reader)
    result = guard.submit(case.binding, case.command, now=NOW)
    assert not result.sent and result.outcome is None
    assert result.decision.reasons == (Reason.PRIOR_EFFECT_UNAVAILABLE,)
    assert case.submitter.sent == []


def test_the_lookup_helper_does_not_read_an_unsupported_type() -> None:
    case = build()  # DispatchLot
    core = Script(TimeoutError("must not be read"))
    seen = prior_effect(request_for(case), core)
    assert seen is OutcomeReason.EFFECT_CONTRACT_UNAVAILABLE and core.calls == 0


def test_a_command_that_differs_from_the_approval_is_not_looked_up() -> None:
    case = build("place-hold")
    core = Script(NOT_FOUND)
    changed = case.command | {"hold_reason": "another"}
    result = guarded(case, core).submit(case.binding, changed, now=NOW)
    assert not result.sent and core.calls == 0 and case.submitter.sent == []


def test_a_command_type_without_an_effect_contract_is_not_looked_up() -> None:
    case = build()  # DispatchLot
    core = Script(TimeoutError("must not be read"))
    result = guarded(case, core).submit(case.binding, case.command, now=NOW)
    assert result.sent and core.calls == 0


def test_one_prior_effect_is_verified_with_zero_additional_sends() -> None:
    flow = Flow(NARROW)
    core = Script(found(flow.effect))
    result = flow.run(activities=flow.activities(core=core))
    assert result.state is WorkflowState.COMPLETED and result.sent is False
    assert result.outcome is not None
    assert result.outcome.state is OutcomeState.VERIFIED_SUCCESS
    assert flow.sends == 0 and core.calls == 2  # before issue, then verification


@pytest.mark.parametrize(
    "answer",
    [None, "bad", "mismatch", "no-reader"],
    ids=["unavailable", "malformed", "mismatch", "no-reader"],
)
def test_an_unusable_lookup_ends_unknown_never_successful(answer: Any) -> None:
    flow = Flow(NARROW)
    if answer == "mismatch":
        answer = found(flow.effect, causation_id="other")
    core: Any = object() if answer == "no-reader" else Script(answer)
    result = flow.run(activities=flow.activities(core=core))
    assert result.state is WorkflowState.MANUAL_INTERVENTION_REQUIRED
    assert result.outcome is not None
    assert result.outcome.state is OutcomeState.UNKNOWN_VERIFY_REQUIRED
    assert result.sent is False and flow.sends == 0


def test_the_exact_command_identity_is_a_prior_effect() -> None:
    request = request_for(build("place-hold"))
    assert prior_effect(request, Script(found(request))) is None


@pytest.mark.parametrize(("change", "reason"), FALSE_MATCHES)
def test_a_false_match_is_never_sent_or_accepted(
    change: dict[str, Any], reason: OutcomeReason
) -> None:
    case = build("place-hold")
    request = request_for(case)
    core = Script(found(request, **change))
    assert prior_effect(request, core) is reason
    result = guarded(case, core).submit(case.binding, case.command, now=NOW)
    assert not result.sent and not result.duplicate and result.outcome is None
    assert result.decision.status is not Status.ALLOWED
    assert case.submitter.sent == []


@pytest.mark.parametrize("sent_first", [False, True], ids=["before-send", "after-send"])
@pytest.mark.parametrize(("change", "reason"), FALSE_MATCHES)
def test_a_false_match_never_completes_the_workflow(
    change: dict[str, Any], reason: OutcomeReason, sent_first: bool
) -> None:
    flow = Flow(NARROW)
    core = Script(found(flow.effect, **change))
    if sent_first:  # NOT_FOUND until the send, then the false match at verification
        flow.core = core
        result = flow.run()
    else:
        result = flow.run(activities=flow.activities(core=core))
    assert result.state is WorkflowState.MANUAL_INTERVENTION_REQUIRED
    assert result.outcome is not None
    assert result.outcome.state is OutcomeState.UNKNOWN_VERIFY_REQUIRED
    assert result.sent is sent_first and flow.sends == int(sent_first)
    if sent_first:
        assert result.outcome.reasons == (reason,)
