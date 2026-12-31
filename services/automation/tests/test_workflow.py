"""Workflow design with stub activities (DN-AUTO-DESIGN, ARCH-INV-053 branches).

The policy, gate, guard and effect check are real; the ports under them, the clock,
the signals and the approval request are test doubles. This is not Temporal
workflow semantics (TEST-AUTO-WORKFLOW), restart or durability evidence.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from automation import (
    ActionBinding,
    ActionGate,
    CoreEffectFact,
    EffectPorts,
    EffectRequest,
    GuardActivities,
    OutcomeReason,
    OutcomeState,
    Reason,
    Signal,
    SignalKind,
    SubmitOutcome,
    SubmitStatus,
    VerificationPolicy,
    WorkflowEndReason,
    WorkflowResult,
    WorkflowState,
    run_protected_action,
)
from automation.effect_ledger import EffectLedger, InMemoryEffectLedger
from automation.model import MalformedRequest
from automation.outcome import Attempt
from doubles import NOW, SCHEMA, binding_for, build, moment
from jsonschema import Draft202012Validator
from test_catalog_gate import NARROW, POLICY, Contexts, context
from test_outcome import Script, found, twin_for

S = OutcomeState
R = OutcomeReason
W = WorkflowState
E = WorkflowEndReason
RETRIES = VerificationPolicy(3, (1.0, 2.0))
TIMEOUT = timedelta(minutes=30)
OUTCOME_SCHEMA = Draft202012Validator(
    json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "contracts/v1/automation-outcome.v1.schema.json"
        ).read_text(encoding="utf-8")
    )
)
NOT_FOUND = CoreEffectFact("NOT_FOUND")


@dataclass
class Queued:
    after: float
    signal: Signal
    hook: Callable[[], None] | None = None


def decided(after: float = 60, ref: str = "req-1", wf: str = "wf-1", hook=None):
    return Queued(after, Signal(SignalKind.DECISION_RECORDED, wf, ref), hook)


def cancel(after: float = 60, wf: str = "wf-1"):
    return Queued(after, Signal(SignalKind.CANCEL, wf))


class Runtime:
    """A simulated clock; a queued signal is delivered when its time is reached."""

    def __init__(self, queued: tuple[Queued, ...]) -> None:
        self.at = NOW
        self.queue = list(queued)

    def now(self) -> datetime:
        return self.at

    def push(self, item: Queued) -> None:
        self.queue.insert(0, item)

    async def next_signal(self, deadline: datetime) -> Signal | None:
        if self.queue:
            due = NOW + timedelta(seconds=self.queue[0].after)
            if due <= deadline:
                item = self.queue.pop(0)
                self.at = max(self.at, due)
                if item.hook:
                    item.hook()
                return item.signal
        self.at = max(self.at, deadline)
        return None


class CoreAfterSend:
    """Core has no event for a command nobody sent; after a send it answers as scripted."""

    def __init__(self, flow: Flow) -> None:
        self.flow = flow

    def find(self, request: EffectRequest) -> Any:
        # A submitter that keeps no list (the worker process) has its own Core double.
        if getattr(self.flow.case.submitter, "sent", None) == []:
            return NOT_FOUND
        return self.flow.core.find(request)


class Flow:
    """One PlaceLotOnHold: ``variant=None`` needs approval, ``NARROW`` does not."""

    def __init__(self, variant: str | None = None, **gates: Any) -> None:
        self.case = build("place-hold")
        self.contexts = Contexts(context(variant=variant, **gates))
        self.effect = EffectRequest.from_command(self.case.binding, self.case.command)
        self.core = Script(found(self.effect))
        self.twin = Script(twin_for(self.effect))
        self.asked: list[ActionBinding] = []
        self.ledger: EffectLedger | None = None  # set to share it across restarts
        self.ref: Any = "req-1"
        self.runtime = Runtime(())

    def request(self, binding: ActionBinding) -> str:
        self.asked.append(binding)
        if isinstance(self.ref, Exception):
            raise self.ref
        return self.ref

    def activities(
        self, kind: type[GuardActivities] = GuardActivities, *, core: Any = None
    ):
        ports = self.case.providers
        return kind(
            gate=ActionGate(POLICY),
            policy_contexts=self.contexts,
            command_schema=SCHEMA,
            state=ports,
            approvals=ports,
            validator=ports,
            submitter=self.case.submitter,
            approval_requester=self,
            effects=EffectPorts(core or CoreAfterSend(self), self.twin),
            ledger=self.ledger or InMemoryEffectLedger(),
        )

    def run(
        self,
        *queued: Queued,
        activities: Any = None,
        runtime: Runtime | None = None,
    ) -> WorkflowResult:
        self.runtime = runtime or Runtime(queued)
        result = asyncio.run(
            run_protected_action(
                "wf-1",
                self.case.binding,
                self.case.command,
                activities=activities or self.activities(),
                runtime=self.runtime,
                approval_timeout=TIMEOUT,
                verification=RETRIES,
            )
        )
        if result.outcome is not None:
            OUTCOME_SCHEMA.validate(result.outcome.record())
            assert result.end_reason is None
        return result

    @property
    def sends(self) -> int:
        return len(self.case.submitter.sent)


def assert_nothing_sent(
    flow: Flow, result: WorkflowResult, state: W, reason: WorkflowEndReason
) -> None:
    assert result.state is state and result.end_reason is reason
    assert result.outcome is None  # this instance cannot speak for the action
    assert result.sent is False and flow.sends == 0 and flow.core.calls == 0


def outcome_of(result: WorkflowResult) -> Any:
    assert result.outcome is not None
    return result.outcome


def test_an_automatic_action_is_sent_once_and_completes_on_the_verified_effect() -> (
    None
):
    flow = Flow(NARROW)
    result = flow.run()
    assert result.state is W.COMPLETED and outcome_of(result).effect_verified
    assert result.sent and flow.sends == 1
    assert not flow.asked and flow.case.providers.calls["approval"] == 0
    assert result.lifecycle == ("CREATED", "RUNNING", "COMPLETED")
    assert (result.definition_id, result.definition_version) == (
        "SINGLE_PROTECTED_ACTION",
        1,
    )
    assert result.initial_policy_revision == POLICY.policy_version
    assert result.submit_policy_revisions == (POLICY.policy_version,)


def test_an_approved_action_waits_then_revalidates_and_completes() -> None:
    flow = Flow()
    seen: list[int] = []
    result = flow.run(
        decided(hook=lambda: seen.append(flow.case.providers.calls["state"]))
    )
    assert result.state is W.COMPLETED and flow.sends == 1
    assert flow.asked == [flow.case.binding]
    assert seen == [0] and flow.case.providers.calls["state"] == 1
    assert result.lifecycle == (
        "CREATED",
        "RUNNING",
        "WAITING:WAITING_FOR_APPROVAL",
        "RUNNING",
        "COMPLETED",
    )


@pytest.mark.parametrize(
    "change",
    [
        {"expires_at": moment(-1)},
        {"revoked": True},
        {"approver_id": "ai-triage"},
        {"plan_id": "plan-2"},
        {"authenticated": False},
    ],
    ids=["expired", "revoked", "self", "other-plan", "unauthenticated"],
)
def test_an_approval_that_cannot_authorize_ends_the_wait_without_a_send(
    change: dict[str, Any],
) -> None:
    flow = Flow()
    flow.case.change("approval", **change)
    result = flow.run(decided(), decided(120))
    assert_nothing_sent(flow, result, W.CANCELLED, E.APPROVAL_NOT_SATISFIED)
    assert result.guard_reasons


@pytest.mark.parametrize("pending", ["missing", "not-yet-valid"])
def test_an_early_wake_up_keeps_waiting_for_the_real_approval(pending: str) -> None:
    flow = Flow()
    facts = flow.case.providers.facts
    genuine = facts["approval"]
    if pending == "missing":
        facts["approval"] = None
    else:
        flow.case.change("approval", approved_at=moment(5))
        genuine = facts["approval"]
    sends_at_wake: list[int] = []

    def approve() -> None:
        sends_at_wake.append(flow.sends)
        facts["approval"] = genuine

    result = flow.run(
        decided(10),
        decided(20),
        decided(30, ref="req-2"),
        decided(360, hook=approve),
        decided(370),
    )
    assert result.state is W.COMPLETED and flow.sends == 1
    assert sends_at_wake == [0] and len(flow.asked) == 1
    assert result.lifecycle.count("WAITING:WAITING_FOR_APPROVAL") == 3


@pytest.mark.parametrize("pending", ["missing", "not-yet-valid"])
def test_early_wake_ups_do_not_move_the_approval_deadline(pending: str) -> None:
    flow = Flow()
    if pending == "missing":
        flow.case.providers.facts["approval"] = None
    else:
        flow.case.change("approval", approved_at=moment(45))
    result = flow.run(decided(600), decided(1500))
    assert_nothing_sent(flow, result, W.CANCELLED, E.APPROVAL_WAIT_EXPIRED)
    assert flow.runtime.now() == NOW + TIMEOUT


@pytest.mark.parametrize(
    "queued",
    [(), (decided(after=TIMEOUT.total_seconds()),)],
    ids=["silent", "at-the-deadline"],
)
def test_the_approval_wait_is_bounded(queued: tuple[Queued, ...]) -> None:
    flow = Flow()
    result = flow.run(*queued)
    assert_nothing_sent(flow, result, W.CANCELLED, E.APPROVAL_WAIT_EXPIRED)
    assert flow.runtime.now() == NOW + TIMEOUT


OTHERS = (
    decided(after=1, wf="wf-2"),
    decided(after=2, ref="req-2"),
    Queued(3, Signal(SignalKind.DECISION_RECORDED, "wf-1")),
    cancel(after=4, wf="wf-2"),
)


def test_only_the_exact_signal_wakes_the_workflow() -> None:
    silent = Flow()
    result = silent.run(*OTHERS)
    assert_nothing_sent(silent, result, W.CANCELLED, E.APPROVAL_WAIT_EXPIRED)
    assert result.ignored_signals == 4 and not result.cancel_requested
    woken = Flow()
    assert woken.run(*OTHERS, decided()).state is W.COMPLETED


def test_duplicate_wake_ups_send_once() -> None:
    flow = Flow()
    result = flow.run(decided(10), decided(10), decided(10))
    assert result.state is W.COMPLETED and flow.sends == 1
    assert result.ignored_signals == 2


@pytest.mark.parametrize(
    ("variant", "queued"),
    [
        (None, (cancel(10),)),
        (None, (decided(10), cancel(10))),
        (NARROW, (cancel(0),)),
    ],
    ids=["while-waiting", "with-the-decision", "no-approval-needed"],
)
def test_a_cancel_before_the_send_has_no_effect(
    variant: str | None, queued: tuple[Queued, ...]
) -> None:
    flow = Flow(variant)
    result = flow.run(*queued)
    assert_nothing_sent(flow, result, W.CANCELLED, E.CANCEL_REQUESTED)
    assert result.cancel_requested


@pytest.mark.parametrize(
    ("core", "state", "outcome"),
    [
        (None, W.COMPLETED, S.VERIFIED_SUCCESS),
        (NOT_FOUND, W.MANUAL_INTERVENTION_REQUIRED, S.UNKNOWN_VERIFY_REQUIRED),
    ],
    ids=["effect-found", "effect-unknown"],
)
def test_a_cancel_after_the_send_still_verifies_and_never_claims_cancellation(
    core: CoreEffectFact | None, state: W, outcome: S
) -> None:
    flow = Flow(NARROW)
    if core:
        flow.core = Script(core)
    runtime = Runtime(())
    flow.case.submitter.before_return = lambda: runtime.push(cancel(0))
    result = flow.run(runtime=runtime)
    assert (result.state, outcome_of(result).state) == (state, outcome)
    assert result.cancel_requested and result.sent and flow.sends == 1


def test_state_that_moved_during_the_wait_stops_the_send() -> None:
    flow = Flow()
    result = flow.run(decided(hook=flow.case.moved_on))
    assert_nothing_sent(flow, result, W.FAILED, E.NOT_ALLOWED_TO_SEND)
    assert Reason.STATE_STALE in result.guard_reasons


def test_an_approval_once_required_stays_required_if_policy_relaxes() -> None:
    flow = Flow()
    flow.case.providers.facts["approval"] = None  # e.g. the decision was a rejection

    def relax() -> None:
        flow.contexts.value = context(variant=NARROW)

    result = flow.run(decided(hook=relax), decided(120))
    assert_nothing_sent(flow, result, W.CANCELLED, E.APPROVAL_WAIT_EXPIRED)


@pytest.mark.parametrize(
    "value",
    [
        context(state_fresh=False),
        context(variant="BROAD"),
        context(policy_version="0.0.0"),
        None,
        RuntimeError("down"),
        "not a context",
    ],
    ids=["stale", "variant", "version", "absent", "down", "malformed"],
)
def test_a_denied_or_unavailable_policy_asks_nobody_and_sends_nothing(
    value: Any,
) -> None:
    flow = Flow()
    flow.contexts.value = value
    result = flow.run(decided())
    assert_nothing_sent(flow, result, W.FAILED, E.NOT_ALLOWED_TO_SEND)
    assert not flow.asked


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("state", RuntimeError("down")),
        ("state", "not a fact"),
        ("approval", RuntimeError("down")),
        ("validation", None),
        ("validation", RuntimeError("down")),
    ],
)
def test_an_unavailable_or_malformed_provider_stops_the_send(
    name: str, value: Any
) -> None:
    flow = Flow()
    flow.case.providers.facts[name] = value
    result = flow.run(decided())
    assert_nothing_sent(flow, result, W.FAILED, E.NOT_ALLOWED_TO_SEND)


@pytest.mark.parametrize("ref", [RuntimeError("down"), "", " ", None])
def test_without_a_request_reference_nothing_waits_or_sends(ref: Any) -> None:
    flow = Flow()
    flow.ref = ref
    result = flow.run(decided())
    assert_nothing_sent(flow, result, W.FAILED, E.NOT_ALLOWED_TO_SEND)
    assert "WAITING:WAITING_FOR_APPROVAL" not in result.lifecycle


@pytest.mark.parametrize(
    ("status", "outcome"),
    [
        (SubmitStatus.REJECTED, S.REJECTED),
        (SubmitStatus.CONFLICT, S.FAILED_KNOWN),
    ],
)
def test_a_core_refusal_fails_without_looking_for_an_effect(
    status: SubmitStatus, outcome: S
) -> None:
    flow = Flow(NARROW)
    flow.case.submitter.outcome = SubmitOutcome(status)
    result = flow.run()
    assert (result.state, outcome_of(result).state) == (W.FAILED, outcome)
    assert flow.sends == 1 and flow.core.calls == 0


@pytest.mark.parametrize("answer", ["accepted", "lost"])
def test_an_unconfirmed_effect_is_checked_a_bounded_number_of_times_and_not_resent(
    answer: str,
) -> None:
    flow = Flow(NARROW)
    if answer == "lost":
        flow.case.submitter.outcome = TimeoutError("no response")
    flow.core = Script(NOT_FOUND)
    result = flow.run()
    assert result.state is W.MANUAL_INTERVENTION_REQUIRED
    assert outcome_of(result).state is S.UNKNOWN_VERIFY_REQUIRED
    assert outcome_of(result).reasons == (R.CORE_EFFECT_NOT_FOUND,)
    assert outcome_of(result).attempts == flow.core.calls == 3
    assert flow.sends == 1
    assert flow.runtime.now() == NOW + timedelta(seconds=3)
    assert result.lifecycle.count("WAITING:WAITING_FOR_TIMER") == 2


def test_a_lost_response_completes_only_through_the_verified_effect() -> None:
    flow = Flow(NARROW)
    flow.case.submitter.outcome = TimeoutError("no response")
    result = flow.run()
    assert result.state is W.COMPLETED
    assert outcome_of(result).core_outcome == "UNRESOLVED"
    assert flow.sends == 1


@pytest.mark.parametrize(
    ("first", "state"),
    [
        (SubmitOutcome(SubmitStatus.ACCEPTED), W.COMPLETED),
        (TimeoutError("no response"), W.MANUAL_INTERVENTION_REQUIRED),
    ],
    ids=["recorded", "unresolved"],
)
def test_a_second_instance_never_resends_or_reports_no_effect(
    first: Any, state: W
) -> None:
    flow = Flow(NARROW)
    flow.case.submitter.outcome = first
    if isinstance(first, Exception):
        flow.core = Script(NOT_FOUND)
    shared = flow.activities()
    flow.run(activities=shared)
    again = flow.run(activities=shared)
    assert again.state is state and not again.sent and flow.sends == 1
    assert outcome_of(again).state is not S.CANCELED_BEFORE_EFFECT


@pytest.mark.parametrize("same_guard", [True, False], ids=["shared", "separate"])
@pytest.mark.parametrize(
    ("how", "reason"),
    [
        ("cancel", E.CANCEL_REQUESTED),
        ("timeout", E.APPROVAL_WAIT_EXPIRED),
        ("denied", E.NOT_ALLOWED_TO_SEND),
        ("provider", E.NOT_ALLOWED_TO_SEND),
    ],
)
def test_a_later_instance_that_stops_claims_nothing_about_a_sent_action(
    how: str, reason: WorkflowEndReason, same_guard: bool
) -> None:
    flow = Flow()
    shared = flow.activities()
    first = flow.run(decided(), activities=shared)
    assert outcome_of(first).effect_verified and flow.sends == 1
    queued: tuple[Queued, ...] = ()
    if how == "cancel":
        queued = (cancel(10),)
    elif how == "denied":
        flow.contexts.value = context(state_fresh=False)
    elif how == "provider":
        flow.contexts.value = RuntimeError("down")
    second = flow.run(*queued, activities=shared if same_guard else flow.activities())
    assert second.outcome is None and second.end_reason is reason
    assert second.sent is False and flow.sends == 1


@pytest.mark.parametrize(
    "answer",
    [
        None,
        "verified",
        Attempt("no", False, (), "evt-1", "VERIFIED"),  # pyright: ignore
        Attempt(True, False, (), None, "VERIFIED"),
        Attempt(True, False, (), "evt-1", "PENDING"),
        Attempt(False, "yes", (R.TWIN_PENDING,)),  # pyright: ignore
    ],
    ids=["none", "text", "truthy", "no-event", "pending", "retry-text"],
)
def test_a_malformed_verification_answer_after_a_send_stays_unknown(
    answer: Any,
) -> None:
    class Broken(GuardActivities):
        async def verify(self, request: EffectRequest) -> Any:
            return answer

    flow = Flow(NARROW)
    result = flow.run(activities=flow.activities(Broken))
    assert result.state is W.MANUAL_INTERVENTION_REQUIRED and flow.sends == 1
    assert outcome_of(result).state is S.UNKNOWN_VERIFY_REQUIRED
    assert outcome_of(result).reasons == (R.VERIFICATION_INTERRUPTED,)


def test_a_submission_without_a_decision_is_treated_as_possibly_sent() -> None:
    class Broken(GuardActivities):
        async def submit(self, *args: Any, **kwargs: Any) -> Any:
            report = await super().submit(*args, **kwargs)
            broken = replace(report.submission, decision="ALLOWED")  # pyright: ignore
            return replace(report, submission=broken)

    flow = Flow(NARROW)
    flow.core = Script(NOT_FOUND)
    result = flow.run(activities=flow.activities(Broken))
    assert outcome_of(result).state is S.UNKNOWN_VERIFY_REQUIRED
    assert result.sent is None and flow.sends == 1


# ---- policy provenance (AUTO-INV-10)

V = POLICY.policy_version


class AnyVersion:
    """The real classification reported under the context's own version."""

    def evaluate(self, context: Any) -> Any:
        known = dict(context) | {"policy_version": V}
        return replace(POLICY.evaluate(known), policy_version=context["policy_version"])


@pytest.mark.parametrize(
    ("changed", "checked"),
    [
        (context(policy_version="0.0.0"), "0.0.0"),
        (context(state_fresh=False), V),
        (None, None),
        (RuntimeError("down"), None),
    ],
    ids=["unknown-version", "denied", "absent", "down"],
)
def test_a_policy_change_during_the_wait_keeps_the_original_revision(
    changed: Any, checked: str | None
) -> None:
    flow = Flow()

    def change() -> None:
        flow.contexts.value = changed

    result = flow.run(decided(hook=change))
    assert_nothing_sent(flow, result, W.FAILED, E.NOT_ALLOWED_TO_SEND)
    assert result.initial_policy_revision == V
    assert result.submit_policy_revisions == (checked,)


def test_a_newer_allowing_policy_is_reported_beside_the_original() -> None:
    flow = Flow()

    def change() -> None:
        flow.contexts.value = context(policy_version="9.9.9")

    activities = GuardActivities(
        gate=ActionGate(AnyVersion()),
        policy_contexts=flow.contexts,
        command_schema=SCHEMA,
        state=flow.case.providers,
        approvals=flow.case.providers,
        validator=flow.case.providers,
        submitter=flow.case.submitter,
        approval_requester=flow,
        effects=EffectPorts(CoreAfterSend(flow), flow.twin),
        ledger=InMemoryEffectLedger(),
    )
    result = flow.run(decided(hook=change), activities=activities)
    assert result.state is W.COMPLETED and flow.sends == 1
    assert (result.initial_policy_revision, result.submit_policy_revisions) == (
        V,
        ("9.9.9",),
    )


def test_every_submit_attempt_is_in_the_history_and_no_attempt_is_empty() -> None:
    early = Flow()
    facts = early.case.providers.facts
    genuine, facts["approval"] = facts["approval"], None

    def approve() -> None:
        facts["approval"] = genuine

    result = early.run(decided(10), decided(60, hook=approve))
    assert result.submit_policy_revisions == (V, V) and early.sends == 1
    silent = Flow().run()
    assert silent.submit_policy_revisions == () and silent.initial_policy_revision == V
    refused = Flow()
    refused.contexts.value = context(state_fresh=False)
    denied = refused.run()
    assert denied.initial_policy_revision == V and denied.submit_policy_revisions == ()


def test_an_attempt_that_never_reaches_the_policy_reports_no_revision() -> None:
    flow = Flow(NARROW)
    shared = flow.activities()
    flow.run(activities=shared)
    again = flow.run(activities=shared)
    assert again.initial_policy_revision == V
    assert again.submit_policy_revisions == (None,) and flow.sends == 1


def test_a_failing_submit_activity_is_treated_as_possibly_sent() -> None:
    class Broken(GuardActivities):
        async def submit(self, *args: Any, **kwargs: Any) -> Any:
            await super().submit(*args, **kwargs)
            raise RuntimeError("worker lost")

    flow = Flow(NARROW)
    flow.core = Script(NOT_FOUND)
    result = flow.run(activities=flow.activities(Broken))
    assert result.state is W.MANUAL_INTERVENTION_REQUIRED
    assert outcome_of(result).state is S.UNKNOWN_VERIFY_REQUIRED
    assert flow.sends == 1 and result.sent is None


def test_a_failing_verify_activity_leaves_the_effect_unknown() -> None:
    class Broken(GuardActivities):
        async def verify(self, request: EffectRequest) -> Any:
            raise RuntimeError("worker lost")

    flow = Flow(NARROW)
    result = flow.run(activities=flow.activities(Broken))
    assert result.state is W.MANUAL_INTERVENTION_REQUIRED
    assert outcome_of(result).reasons == (R.VERIFICATION_INTERRUPTED,)


def test_a_failing_signal_source_during_the_wait_sends_nothing() -> None:
    class Broken(Runtime):
        async def next_signal(self, deadline: datetime) -> Signal | None:
            raise RuntimeError("engine down")

    flow = Flow()
    result = flow.run(runtime=Broken(()))
    assert_nothing_sent(flow, result, W.FAILED, E.NOT_ALLOWED_TO_SEND)


def test_a_command_that_fails_the_published_schema_is_never_sent() -> None:
    flow = Flow(NARROW)
    flow.case.command["unknown_field"] = "x"
    flow.case.binding = binding_for(flow.case.command)
    assert_nothing_sent(flow, flow.run(), W.FAILED, E.NOT_ALLOWED_TO_SEND)


@pytest.mark.parametrize(
    ("workflow_id", "timeout", "change"),
    [
        (" ", TIMEOUT, {}),
        ("wf-1", timedelta(0), {}),
        ("wf-1", TIMEOUT, {"hold_reason": "another reason"}),
    ],
    ids=["workflow-id", "timeout", "not-the-bound-command"],
)
def test_a_malformed_start_raises_before_anything_runs(
    workflow_id: str, timeout: timedelta, change: dict[str, Any]
) -> None:
    flow = Flow()
    with pytest.raises(MalformedRequest):
        asyncio.run(
            run_protected_action(
                workflow_id,
                flow.case.binding,
                flow.case.command | change,
                activities=flow.activities(),
                runtime=Runtime(()),
                approval_timeout=timeout,
                verification=RETRIES,
            )
        )
    assert flow.contexts.calls == 0 and not flow.asked and flow.sends == 0
