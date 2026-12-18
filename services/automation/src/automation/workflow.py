"""Engine-neutral design of one protected action's workflow (DN-AUTO-DESIGN).

Validate, request approval, wait, revalidate and submit once, then verify the
effect. It composes ``ActionGate``, ``GuardedSubmitter`` and ``verify_attempt`` and
adds no authority. Nothing here is durable: there is no Temporal, worker or stored
state, so it claims nothing about restarts or a single send across processes.

A signal only wakes the workflow. The guard reads the approval back and judges it
immediately before the send, and an action that once needed approval keeps needing
it. State names come from docs/02 Automation Architecture and stay internal: this
publishes no IC-AUTO-001 state or IC-AUTO-002 approval request contract.

An instance that ends without sending reports its own state and no action outcome:
another instance or process may have sent the same action, so it cannot claim
CANCELED_BEFORE_EFFECT. Closing that needs real engine identity or reconciliation.
"""

from __future__ import annotations

import contextlib
import copy
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol

from automation.command import CommandSchema, snapshot
from automation.gate import ActionGate, GatePolicyPort, PolicyContextPort
from automation.model import (
    POLICY_ALLOW,
    ActionBinding,
    Decision,
    MalformedRequest,
    PolicyFact,
    Reason,
    ident,
)
from automation.outcome import (
    Attempt,
    AutomationOutcome,
    EffectPorts,
    EffectRequest,
    OutcomeReason,
    OutcomeState,
    VerificationPolicy,
    classify,
    conclude_attempt,
    usable_attempt,
    verify_attempt,
)
from automation.revalidation import (
    ApprovalPort,
    PolicyPort,
    Ports,
    StateReader,
    ValidatorPort,
)
from automation.submission import CommandSubmitter, GuardedSubmitter, Submission

DEFINITION_ID = "SINGLE_PROTECTED_ACTION"
DEFINITION_VERSION = 1

_APPROVAL_REFUSALS = frozenset(
    {
        Reason.APPROVAL_MISSING,
        Reason.APPROVAL_INVALID,
        Reason.APPROVAL_BINDING_MISMATCH,
        Reason.APPROVAL_NOT_YET_VALID,
        Reason.APPROVAL_EXPIRED,
        Reason.SELF_APPROVAL,
    }
)
# No decision to judge yet: keep waiting for one until the original deadline.
_APPROVAL_PENDING = frozenset({Reason.APPROVAL_MISSING, Reason.APPROVAL_NOT_YET_VALID})
# The guard refused because this action may already have reached Core.
_MAY_HAVE_BEEN_SENT = frozenset(
    {Reason.PRIOR_ATTEMPT_UNRESOLVED, Reason.IDENTITY_CONFLICT}
)


class WorkflowState(StrEnum):
    CREATED = "CREATED"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    MANUAL_INTERVENTION_REQUIRED = "MANUAL_INTERVENTION_REQUIRED"


class WaitReason(StrEnum):
    """Both waits are on the wall clock."""

    WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
    WAITING_FOR_TIMER = "WAITING_FOR_TIMER"


class WorkflowEndReason(StrEnum):
    """Why this instance ended without sending. Not an action outcome."""

    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    APPROVAL_WAIT_EXPIRED = "APPROVAL_WAIT_EXPIRED"
    APPROVAL_NOT_SATISFIED = "APPROVAL_NOT_SATISFIED"
    NOT_ALLOWED_TO_SEND = "NOT_ALLOWED_TO_SEND"


class SignalKind(StrEnum):
    DECISION_RECORDED = "DECISION_RECORDED"
    CANCEL = "CANCEL"


@dataclass(frozen=True)
class Signal:
    """A wake-up. It carries no decision and no authority."""

    kind: SignalKind
    workflow_id: str
    request_ref: str | None = None


class WorkflowRuntime(Protocol):
    """The engine's clock, timers and signal queue."""

    def now(self) -> datetime: ...

    async def next_signal(self, deadline: datetime) -> Signal | None:
        """A queued signal first; ``None`` once ``deadline`` has passed."""
        ...


class ApprovalRequester(Protocol):
    def request(self, binding: ActionBinding) -> str:
        """Ask for a human decision on exactly this binding; return an opaque
        reference. An internal boundary with no implementation here."""
        ...


@dataclass(frozen=True)
class SubmitReport:
    """One submit attempt and the policy revision the guard actually checked in it;
    ``None`` when no policy answer was obtained."""

    submission: Submission
    checked_policy_revision: str | None


class WorkflowActivities(Protocol):
    async def validate(
        self, binding: ActionBinding, command: Mapping[str, Any]
    ) -> PolicyFact | None: ...

    async def request_approval(self, binding: ActionBinding) -> str: ...

    async def submit(
        self,
        binding: ActionBinding,
        command: Mapping[str, Any],
        *,
        approval_required: bool,
        now: datetime,
    ) -> SubmitReport:
        """Revalidate and send. An engine must never retry this automatically; the
        workflow calls it again only after it reported that nothing was sent because
        the approval is still pending."""
        ...

    async def verify(self, request: EffectRequest) -> Attempt: ...


# The policy revisions answered during the current submit attempt.
_CHECKED: ContextVar[list[str] | None] = ContextVar("automation_checked", default=None)


class _KeepsApproval:
    """The guard's policy port; it can add the approval requirement, never drop it."""

    def __init__(self, inner: PolicyPort) -> None:
        self._inner = inner
        self.required: set[str] = set()

    def evaluate(self, binding: ActionBinding) -> PolicyFact | None:
        fact = self._inner.evaluate(binding)
        checked = _CHECKED.get()
        if checked is not None and isinstance(fact, PolicyFact) and fact.well_formed():
            checked.append(fact.policy_revision)
        if fact is None or binding.action_id not in self.required:
            return fact
        return replace(fact, human_approval_required=True)


class GuardActivities:
    """Activities over the real gate, guard and effect check, on injected ports.

    One instance shares one ``GuardedSubmitter``, so its process-local ledger
    covers every workflow that uses it. No port has a default.
    """

    def __init__(
        self,
        *,
        gate: ActionGate,
        policy_contexts: PolicyContextPort,
        command_schema: CommandSchema,
        state: StateReader,
        approvals: ApprovalPort,
        validator: ValidatorPort,
        submitter: CommandSubmitter,
        approval_requester: ApprovalRequester,
        effects: EffectPorts,
    ) -> None:
        self._schema = command_schema
        self._policy = _KeepsApproval(GatePolicyPort(gate, policy_contexts))
        self._guard = GuardedSubmitter(
            submitter,
            Ports(command_schema, state, self._policy, approvals, validator),
        )
        self._requester = approval_requester
        self._effects = effects

    async def validate(
        self, binding: ActionBinding, command: Mapping[str, Any]
    ) -> PolicyFact | None:
        if self._schema.violations(command):
            raise MalformedRequest("/command")
        return self._policy.evaluate(binding)

    async def request_approval(self, binding: ActionBinding) -> str:
        return self._requester.request(binding)

    async def submit(
        self,
        binding: ActionBinding,
        command: Mapping[str, Any],
        *,
        approval_required: bool,
        now: datetime,
    ) -> SubmitReport:
        if approval_required:
            self._policy.required.add(binding.action_id)
        checked: list[str] = []
        token = _CHECKED.set(checked)
        try:
            submission = self._guard.submit(binding, command, now=now)
        finally:
            _CHECKED.reset(token)
        return SubmitReport(submission, checked[-1] if checked else None)

    async def verify(self, request: EffectRequest) -> Attempt:
        return verify_attempt(request, self._effects)


@dataclass(frozen=True)
class WorkflowResult:
    """How one instance ended.

    ``sent`` says whether this instance handed the command to the submitter, and is
    ``None`` when the submit activity failed so that it cannot be known.
    ``outcome`` is the action's outcome; it is ``None``, with ``end_reason`` set,
    when this instance stopped without anything establishing one.

    ``initial_policy_revision`` is the version this instance was validated under and
    is never replaced. ``submit_policy_revisions`` has one entry per submit attempt:
    the version the guard checked, or ``None`` when it obtained no policy answer.
    """

    workflow_id: str
    definition_id: str
    definition_version: int
    state: WorkflowState
    outcome: AutomationOutcome | None
    end_reason: WorkflowEndReason | None
    lifecycle: tuple[str, ...]
    initial_policy_revision: str | None
    submit_policy_revisions: tuple[str | None, ...]
    sent: bool | None
    cancel_requested: bool
    guard_reasons: tuple[Reason, ...]
    ignored_signals: int


async def run_protected_action(
    workflow_id: str,
    binding: ActionBinding,
    command: Mapping[str, Any],
    *,
    activities: WorkflowActivities,
    runtime: WorkflowRuntime,
    approval_timeout: timedelta,
    verification: VerificationPolicy,
) -> WorkflowResult:
    """Run one instance for one action.

    Raises ``MalformedRequest`` before starting when the command is not the one the
    binding approves. Timeout and verification bounds are required: no action has a
    published default. Cancelling the running task is not a supported cancel path;
    send a ``CANCEL`` signal.
    """
    if not ident(workflow_id):
        raise MalformedRequest("/workflow_id")
    if approval_timeout <= timedelta(0):
        raise MalformedRequest("/approval_timeout")
    content = snapshot(command)
    if not isinstance(content, Mapping):
        raise MalformedRequest("/command")
    request = EffectRequest.from_command(binding, content)
    run = _Run(workflow_id, binding, content, request, activities, runtime)
    return await run.execute(approval_timeout, verification)


class _Run:
    def __init__(
        self,
        workflow_id: str,
        binding: ActionBinding,
        command: Mapping[str, Any],
        request: EffectRequest,
        activities: WorkflowActivities,
        runtime: WorkflowRuntime,
    ) -> None:
        self.workflow_id = workflow_id
        self.binding = binding
        self.command = command
        self.request = request
        self.activities = activities
        self.runtime = runtime
        self.lifecycle = [WorkflowState.CREATED.value, WorkflowState.RUNNING.value]
        self.initial_policy_revision: str | None = None
        self.submit_policy_revisions: list[str | None] = []
        self.sent: bool | None = False
        self.cancel_requested = False
        self.guard_reasons: tuple[Reason, ...] = ()
        self.ignored = 0

    async def execute(
        self, approval_timeout: timedelta, verification: VerificationPolicy
    ) -> WorkflowResult:
        try:
            policy = await self.activities.validate(
                self.binding, copy.deepcopy(self.command)
            )
        except Exception:
            policy = None
        if not isinstance(policy, PolicyFact) or not policy.well_formed():
            return self._not_sent(WorkflowState.FAILED)
        self.initial_policy_revision = policy.policy_revision
        if policy.decision != POLICY_ALLOW:
            return self._not_sent(WorkflowState.FAILED)
        if policy.human_approval_required:
            return await self._approve_and_submit(approval_timeout, verification)
        if (ended := await self._stop_before_send()) is not None:
            return ended
        resolved = self._resolve(await self._submit(False), may_wait=False)
        assert resolved is not None  # only an approval wait can stay pending
        return await self._conclude(resolved, verification)

    async def _approve_and_submit(
        self, timeout: timedelta, verification: VerificationPolicy
    ) -> WorkflowResult:
        """Ask once, then on each matching wake-up let the guard judge the facts."""
        try:
            ref = await self.activities.request_approval(self.binding)
        except Exception:
            ref = None
        if not isinstance(ref, str) or not ident(ref):
            return self._not_sent(WorkflowState.FAILED)
        self._waiting(WaitReason.WAITING_FOR_APPROVAL)
        try:
            deadline = self.runtime.now() + timeout
        except Exception:
            return self._not_sent(WorkflowState.FAILED)
        while True:
            try:
                signal = await self.runtime.next_signal(deadline)
                if signal is not None and self._cancels(signal):
                    return self._not_sent(
                        WorkflowState.CANCELLED, WorkflowEndReason.CANCEL_REQUESTED
                    )
                if signal is None or self.runtime.now() >= deadline:
                    return self._not_sent(
                        WorkflowState.CANCELLED,
                        WorkflowEndReason.APPROVAL_WAIT_EXPIRED,
                    )
                if not self._decides(signal, ref):
                    self.ignored += 1
                    continue
            except Exception:
                return self._not_sent(WorkflowState.FAILED)
            self.lifecycle.append(WorkflowState.RUNNING.value)
            if (ended := await self._stop_before_send()) is not None:
                return ended
            resolved = self._resolve(await self._submit(True), may_wait=True)
            if resolved is not None:
                return await self._conclude(resolved, verification)
            self._waiting(WaitReason.WAITING_FOR_APPROVAL)

    async def _stop_before_send(self) -> WorkflowResult | None:
        try:
            await self._wait_until(self.runtime.now())
        except Exception:
            return self._not_sent(WorkflowState.FAILED)
        if self.cancel_requested:
            return self._not_sent(
                WorkflowState.CANCELLED, WorkflowEndReason.CANCEL_REQUESTED
            )
        return None

    async def _submit(self, approval_required: bool) -> Submission | None:
        """``None`` when it cannot be known whether the command was sent."""
        try:
            report = await self.activities.submit(
                self.binding,
                copy.deepcopy(self.command),
                approval_required=approval_required,
                now=self.runtime.now(),
            )
        except Exception:
            report = None
        submission, checked = None, None
        if isinstance(report, SubmitReport):
            submission, checked = report.submission, report.checked_policy_revision
        self.submit_policy_revisions.append(checked if ident(checked) else None)
        if not isinstance(submission, Submission) or not isinstance(
            submission.decision, Decision
        ):
            self.sent = None
            return None
        self.sent = submission.sent
        self.guard_reasons = submission.decision.reasons
        return submission

    def _resolve(
        self, submission: Submission | None, *, may_wait: bool
    ) -> AutomationOutcome | WorkflowResult | None:
        """The action outcome, an end without one, or ``None`` to keep waiting."""
        if submission is None:
            return classify(self.request, None)  # it may have been sent
        if submission.sent or submission.duplicate:
            return classify(self.request, submission.outcome)
        refused = set(submission.decision.reasons)
        if refused & _MAY_HAVE_BEEN_SENT:
            return classify(self.request, None)
        if may_wait and refused and refused <= _APPROVAL_PENDING:
            return None
        if refused & _APPROVAL_REFUSALS:
            return self._not_sent(
                WorkflowState.CANCELLED, WorkflowEndReason.APPROVAL_NOT_SATISFIED
            )
        return self._not_sent(WorkflowState.FAILED)

    async def _conclude(
        self,
        resolved: AutomationOutcome | WorkflowResult,
        verification: VerificationPolicy,
    ) -> WorkflowResult:
        if isinstance(resolved, WorkflowResult):
            return resolved
        outcome = resolved
        if outcome.state in (
            OutcomeState.ACCEPTED,
            OutcomeState.UNKNOWN_VERIFY_REQUIRED,
        ):
            outcome = await self._verify(outcome, verification)
        # Record a late cancel; the outcome is already decided by what was verified.
        with contextlib.suppress(Exception):
            await self._wait_until(self.runtime.now())
        return self._finish(_STATE_FOR[outcome.state], outcome, None)

    async def _verify(
        self, prior: AutomationOutcome, verification: VerificationPolicy
    ) -> AutomationOutcome:
        interrupted = Attempt(False, False, (OutcomeReason.VERIFICATION_INTERRUPTED,))
        last, done = interrupted, 0
        for index in range(verification.max_attempts):
            if index:
                delay = timedelta(seconds=verification.delays_seconds[index - 1])
                self._waiting(WaitReason.WAITING_FOR_TIMER)
                try:
                    await self._wait_until(self.runtime.now() + delay)
                except Exception:
                    last = interrupted
                    break
                self.lifecycle.append(WorkflowState.RUNNING.value)
            try:
                answer = await self.activities.verify(self.request)
            except Exception:
                answer = None
            done = index + 1
            if answer is None or not usable_attempt(self.request, answer):
                last = interrupted
                break
            last = answer
            if last.verified or not last.retry:
                break
        return conclude_attempt(prior, self.request, last, done)

    async def _wait_until(self, deadline: datetime) -> None:
        """Consume signals up to ``deadline``; only a cancel is remembered."""
        while (signal := await self.runtime.next_signal(deadline)) is not None:
            if not self._cancels(signal):
                self.ignored += 1

    def _cancels(self, signal: Signal) -> bool:
        if (signal.kind, signal.workflow_id) != (SignalKind.CANCEL, self.workflow_id):
            return False
        self.cancel_requested = True
        return True

    def _decides(self, signal: Signal, ref: str) -> bool:
        return (signal.kind, signal.workflow_id, signal.request_ref) == (
            SignalKind.DECISION_RECORDED,
            self.workflow_id,
            ref,
        )

    def _waiting(self, reason: WaitReason) -> None:
        self.lifecycle.append(f"{WorkflowState.WAITING.value}:{reason.value}")

    def _not_sent(
        self,
        state: WorkflowState,
        reason: WorkflowEndReason = WorkflowEndReason.NOT_ALLOWED_TO_SEND,
    ) -> WorkflowResult:
        return self._finish(state, None, reason)

    def _finish(
        self,
        state: WorkflowState,
        outcome: AutomationOutcome | None,
        end_reason: WorkflowEndReason | None,
    ) -> WorkflowResult:
        self.lifecycle.append(state.value)
        return WorkflowResult(
            self.workflow_id,
            DEFINITION_ID,
            DEFINITION_VERSION,
            state,
            outcome,
            end_reason,
            tuple(self.lifecycle),
            self.initial_policy_revision,
            tuple(self.submit_policy_revisions),
            self.sent,
            self.cancel_requested,
            self.guard_reasons,
            self.ignored,
        )


# Only a verified canonical effect completes a workflow. An unknown effect is left
# for a person; it is neither reversed nor resent.
_STATE_FOR = {
    OutcomeState.VERIFIED_SUCCESS: WorkflowState.COMPLETED,
    OutcomeState.UNKNOWN_VERIFY_REQUIRED: WorkflowState.MANUAL_INTERVENTION_REQUIRED,
    OutcomeState.REJECTED: WorkflowState.FAILED,
    OutcomeState.FAILED_KNOWN: WorkflowState.FAILED,
}


__all__ = [
    "DEFINITION_ID",
    "DEFINITION_VERSION",
    "ApprovalRequester",
    "GuardActivities",
    "Signal",
    "SignalKind",
    "SubmitReport",
    "WaitReason",
    "WorkflowActivities",
    "WorkflowEndReason",
    "WorkflowResult",
    "WorkflowRuntime",
    "WorkflowState",
    "run_protected_action",
]
