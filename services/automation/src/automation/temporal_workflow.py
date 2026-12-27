"""Temporal workflow for one protected action (WP-AUTO-001).

It runs the engine-neutral sequence in ``automation.workflow`` on Temporal's clock,
timers and activities. It imports no guard, policy or network code. Every activity
has a bounded timeout and one attempt, so a lost submit is "possibly sent" and is
verified, never resent.

The one exception is opt-in (WP-AUTO-002): ``verify_attempts`` above one lets the
engine retry the read-only effect verification when its activity fails or times out,
for example because its worker died. It reads canonical effects and sends nothing.
An unavailable or missing effect is not an activity failure and is still governed by
the ``VerificationPolicy``, each of whose attempts is one such activity.

``decision_recorded`` only wakes the workflow; the guard reads the approval in the
submit activity. There is no authenticated cancellation transport, so no cancel
signal exists. Engine cancellation is a request to stop this instance: before a
possible send it ends with no action outcome, afterwards it changes nothing but the
record. Termination cannot be intercepted and proves nothing about the action.

The start input is taken undecoded and decoded inside ``run``: the SDK would decode
a typed argument before ``run``, where an error fails the workflow task for ever.
An input that cannot be decoded ends the workflow as ``MalformedInput``. This covers
the single argument the start helper sends; a start with two or more arguments, and
signal and activity arguments, are still decoded by the SDK.

When an instance that ran the action sequence ends, one log record states how long
that sequence was observed, from its first to its last lifecycle change, and how much
of that was spent waiting for approval (WP-AUTO-007). It is an observation on the
workflow's clock, not the engine's start time: it schedules nothing, adds no history
event and is silent on replay. The wait also holds any time the worker was down, so
it is not human think time, and the rest is not a control-plane overhead figure. An
error while observing or logging drops the record and changes nothing else; a log
handler that blocks is not isolated. A clock that steps back omits the durations.

The ``cap.automation.state.v1`` query returns what one run knows about itself, for
the IC-AUTO-001 reader in ``automation.workflow_state``. Identity appears only after
the input is admitted, and the lifecycle is the newest part of it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from temporalio import workflow
from temporalio.api.common.v1 import Payload
from temporalio.common import RawValue, RetryPolicy
from temporalio.exceptions import ApplicationError

from automation.model import ActionBinding, MalformedRequest, PolicyFact
from automation.outcome import Attempt, EffectRequest, VerificationPolicy
from automation.workflow import (
    DEFINITION_ID,
    DEFINITION_VERSION,
    Signal,
    SignalKind,
    SubmitReport,
    WaitReason,
    WorkflowResult,
    WorkflowState,
    run_protected_action,
)
from automation.workflow_context import ContextError, WorkflowContext

WORKFLOW_NAME = "cap.automation.protected-action.v1"
VALIDATE = "cap.automation.validate"
REQUEST_APPROVAL = "cap.automation.request-approval"
SUBMIT = "cap.automation.submit"
VERIFY = "cap.automation.verify"
STATE_QUERY = "cap.automation.state.v1"
TRANSITIONS_QUERY = "cap.automation.history-transitions.v1"
#: Lifecycle entries the state query returns; a longer one keeps its newest.
STATE_TAIL = 64
_ONCE = RetryPolicy(maximum_attempts=1)
#: The engine's attempt count is a signed 32-bit integer, and zero means unlimited.
_MAX_ATTEMPTS = 2**31 - 1
#: Errors a repeated read cannot cure.
_NOT_RETRIED = [ContextError.__name__, MalformedRequest.__name__]
#: Stands for a start with no argument: it has no encoding, so it cannot be decoded.
_NO_INPUT = RawValue(Payload())
#: Durations the converter would read ``true`` as one second.
_DURATIONS = (
    "approval_timeout_seconds",
    "activity_timeout_seconds",
    "submit_timeout_seconds",
)
_APPROVAL_WAIT = (
    f"{WorkflowState.WAITING.value}:{WaitReason.WAITING_FOR_APPROVAL.value}"
)
_ENDED = frozenset(
    state.value
    for state in (
        WorkflowState.COMPLETED,
        WorkflowState.FAILED,
        WorkflowState.CANCELLED,
        WorkflowState.MANUAL_INTERVENTION_REQUIRED,
    )
)


class ApprovalWaits:
    """Time spent in the approval-wait state, on the caller's clock.

    Every state change closes an open interval. A clock that steps back between two
    changes makes the durations unreliable for good: they are dropped, not corrected
    or estimated. All instants must come from one source; the SDK's ``start_time``
    and ``now`` convert the same instant differently by a few microseconds.
    """

    def __init__(self) -> None:
        self.intervals = 0
        self._total = timedelta(0)
        self._stepped_back = False
        self._first: datetime | None = None
        self._last: datetime | None = None
        self._since: datetime | None = None

    def enter(self, state: str, now: datetime) -> None:
        if self._last is None:
            self._first = now
        elif now < self._last:
            self._stepped_back = True
        self._last = now
        if self._since is not None:
            self._total += now - self._since
            self._since = None
        if state == _APPROVAL_WAIT:
            self.intervals += 1
            self._since = now

    def report(self) -> dict[str, Any]:
        """Durations from the first to the last state change, only while the clock
        never stepped back; observed is then the approval wait plus the rest."""
        timing: dict[str, Any] = {
            "timing_valid": False,
            "approval_wait_intervals": self.intervals,
        }
        if self._stepped_back or self._first is None or self._last is None:
            return timing
        observed = self._last - self._first
        return timing | {
            "timing_valid": True,
            "observed_seconds": observed.total_seconds(),
            "approval_wait_seconds": self._total.total_seconds(),
            "other_seconds": (observed - self._total).total_seconds(),
        }


def _positive_duration(value: object, name: str) -> timedelta:
    if type(value) not in (int, float) or not isinstance(value, int | float):
        raise ValueError(f"{name}: a positive representable duration is required")
    try:
        duration = timedelta(seconds=value)
    except (OverflowError, ValueError) as error:
        raise ValueError(
            f"{name}: a positive representable duration is required"
        ) from error
    if duration <= timedelta(0):
        raise ValueError(f"{name}: a positive representable duration is required")
    return duration


@dataclass(frozen=True)
class ProtectedActionInput:
    """Every bound is the caller's; no action has a published default."""

    context: WorkflowContext
    binding: ActionBinding
    command: dict[str, Any]
    approval_timeout_seconds: float
    verification: VerificationPolicy
    activity_timeout_seconds: float
    submit_timeout_seconds: float
    #: Engine attempts of the VERIFY activity only; one keeps no retry. Typed ``Any``
    #: so the converter cannot turn ``true`` or ``1.5`` into an integer.
    verify_attempts: Any = 1

    def require_verify_attempts(self) -> None:
        """Checked at start and in the workflow, not on construction: an error
        while the engine decodes its input would leave the workflow task failing
        and the action's instance open."""
        attempts = self.verify_attempts
        if type(attempts) is not int or not 1 <= attempts <= _MAX_ATTEMPTS:
            raise ValueError("verify_attempts: a positive 32-bit integer is required")

    def __post_init__(self) -> None:
        for name in (
            "approval_timeout_seconds",
            "activity_timeout_seconds",
            "submit_timeout_seconds",
        ):
            _positive_duration(getattr(self, name), name)


def _decode_input(payload: RawValue) -> ProtectedActionInput:
    """The single start argument, decoded by the workflow's configured converter.

    The failure carries a fixed message and no cause: a decode error can quote the
    input.
    """
    converter = workflow.payload_converter()
    try:
        value = converter.from_payload(payload.payload)
        if isinstance(value, Mapping):
            context = value.get("context")
            numbers = [value.get(name) for name in _DURATIONS]
            if isinstance(context, Mapping):
                numbers.append(context.get("simulation_seconds"))
            policy = value.get("verification")
            if isinstance(policy, Mapping):
                # An exact integer: the converter truncates 1.5 and takes true or 2.0.
                if type(policy.get("max_attempts", 1)) is not int:
                    raise TypeError("max_attempts must be an integer")
                delays = policy.get("delays_seconds")
                if isinstance(delays, list):
                    numbers.extend(delays)
            if any(isinstance(number, bool) for number in numbers):
                raise TypeError("a number cannot be a boolean")
        request = converter.from_payload(payload.payload, ProtectedActionInput)
        if not isinstance(request, ProtectedActionInput):  # null decodes to None
            raise TypeError("the input is not an object")
    except (KeyError, RuntimeError, TypeError, ValueError):
        raise ApplicationError(
            "workflow input cannot be admitted",
            type="MalformedInput",
            non_retryable=True,
        ) from None
    return request


def _require_deadlines(request: ProtectedActionInput, now: datetime) -> None:
    for name in (
        "approval_timeout_seconds",
        "activity_timeout_seconds",
        "submit_timeout_seconds",
    ):
        try:
            _ = now + _positive_duration(getattr(request, name), name)
        except OverflowError as error:
            raise ValueError(
                f"{name}: deadline exceeds the UTC datetime range"
            ) from error


@dataclass(frozen=True)
class ValidateInput:
    context: WorkflowContext
    binding: ActionBinding
    command: dict[str, Any]


@dataclass(frozen=True)
class ValidateOutput:
    fact: PolicyFact | None


@dataclass(frozen=True)
class ApprovalInput:
    context: WorkflowContext
    binding: ActionBinding


@dataclass(frozen=True)
class SubmitInput:
    context: WorkflowContext
    binding: ActionBinding
    command: dict[str, Any]
    approval_required: bool
    #: Workflow time when scheduled; diagnostic only, never an authority clock.
    workflow_time: datetime


@dataclass(frozen=True)
class VerifyInput:
    context: WorkflowContext
    binding: ActionBinding
    request: EffectRequest


@dataclass(frozen=True)
class StateSnapshot:
    """One run's own view. The identity fields are None until its input is admitted."""

    run_id: str
    definition_id: str
    definition_version: int
    lifecycle: list[str]
    lifecycle_truncated: bool
    environment_id: str | None = None
    world_id: str | None = None
    action_id: str | None = None
    correlation_id: str | None = None
    simulation_run_id: str | None = None
    branch_id: str | None = None


def workflow_id_for(binding: ActionBinding) -> str:
    """One engine identity per environment, world and action."""
    return workflow_id_for_identity(
        binding.environment_id, binding.world_id, binding.action_id
    )


def workflow_id_for_identity(environment_id: str, world_id: str, action_id: str) -> str:
    identity = [environment_id, world_id, action_id]
    encoded = json.dumps(identity, separators=(",", ":")).encode("utf-8")
    return "cap-action-" + hashlib.sha256(encoded).hexdigest()


class _Runtime:
    """The engine's clock and timers over the signal queue."""

    def __init__(self, signals: deque[Signal]) -> None:
        self._signals = signals

    def now(self) -> datetime:
        return workflow.now()

    async def next_signal(self, deadline: datetime) -> Signal | None:
        if not self._signals:
            remaining = deadline - workflow.now()
            if remaining <= timedelta(0):
                return None
            try:
                await workflow.wait_condition(
                    lambda: bool(self._signals), timeout=remaining
                )
            except TimeoutError:
                return None
        return self._signals.popleft()


class _Activities:
    def __init__(self, request: ProtectedActionInput) -> None:
        self._request = request
        self._timeout = timedelta(seconds=request.activity_timeout_seconds)
        self._submit_timeout = timedelta(seconds=request.submit_timeout_seconds)
        self._verify_retry = _ONCE
        if request.verify_attempts > 1:
            self._verify_retry = RetryPolicy(
                maximum_attempts=request.verify_attempts,
                non_retryable_error_types=_NOT_RETRIED,
            )

    async def _call(
        self,
        name: str,
        argument: object,
        result_type: type,
        timeout: timedelta | None = None,
        retry: RetryPolicy = _ONCE,
    ) -> Any:
        return await workflow.execute_activity(
            name,
            argument,
            result_type=result_type,
            start_to_close_timeout=timeout or self._timeout,
            retry_policy=retry,
        )

    async def validate(
        self, binding: ActionBinding, command: Mapping[str, Any]
    ) -> PolicyFact | None:
        argument = ValidateInput(self._request.context, binding, dict(command))
        answer = await self._call(VALIDATE, argument, ValidateOutput)
        return answer.fact

    async def request_approval(self, binding: ActionBinding) -> str:
        argument = ApprovalInput(self._request.context, binding)
        return await self._call(REQUEST_APPROVAL, argument, str)

    async def submit(
        self,
        binding: ActionBinding,
        command: Mapping[str, Any],
        *,
        approval_required: bool,
        now: datetime,
    ) -> SubmitReport:
        argument = SubmitInput(
            self._request.context, binding, dict(command), approval_required, now
        )
        return await self._call(SUBMIT, argument, SubmitReport, self._submit_timeout)

    async def verify(self, request: EffectRequest) -> Attempt:
        argument = VerifyInput(self._request.context, self._request.binding, request)
        return await self._call(VERIFY, argument, Attempt, retry=self._verify_retry)


@workflow.defn(name=WORKFLOW_NAME)
class ProtectedActionWorkflow:
    def __init__(self) -> None:
        self._signals: deque[Signal] = deque()
        self._lifecycle: list[str] = []
        self._transitions: list[dict[str, Any]] = []
        self._waits: ApprovalWaits | None = ApprovalWaits()
        self._admitted: ProtectedActionInput | None = None

    def _observe(self, state: str) -> None:
        self._lifecycle.append(state)
        now = workflow.now()
        try:
            state_part, _, reason_part = state.partition(":")
            self._transitions.append(
                {
                    "sequence": len(self._transitions) + 1,
                    "recorded_at": now.isoformat().replace("+00:00", "Z"),
                    "state": state_part,
                    "wait_reason": reason_part or None,
                    "actor_kind": "TEMPORAL_WORKFLOW",
                    "summary": f"ProtectedActionWorkflow entered {state}",
                    "evidence_ref": None,
                }
            )
        except Exception:
            pass
        if self._waits is None:
            return
        # Diagnostics only: a failure here must not touch the action.
        try:
            self._waits.enter(state, now)
            if state in _ENDED:
                timing = {"end_state": state} | self._waits.report()
                workflow.logger.info(
                    "protected action timing %s",
                    timing,
                    extra={"automation_timing": timing},
                )
        except Exception:
            self._waits = None  # a missed change would make the durations wrong

    @workflow.run
    async def run(self, payload: RawValue = _NO_INPUT) -> WorkflowResult:
        request = _decode_input(payload)
        try:
            request.require_verify_attempts()
            _require_deadlines(request, workflow.now())
            if workflow.info().workflow_id != workflow_id_for(request.binding):
                raise ContextError("workflow id does not match the action")
            request.context.require_matches(request.binding, request.command)
        except ValueError as error:
            raise ApplicationError(
                str(error), type=type(error).__name__, non_retryable=True
            ) from error
        self._admitted = request
        action = asyncio.ensure_future(self._action(request))
        while True:
            try:
                return await asyncio.shield(action)
            except asyncio.CancelledError:
                if action.done():
                    return action.result()
                self._signals.append(
                    Signal(SignalKind.CANCEL, workflow.info().workflow_id)
                )

    async def _action(self, request: ProtectedActionInput) -> WorkflowResult:
        try:
            return await run_protected_action(
                workflow.info().workflow_id,
                request.binding,
                request.command,
                activities=_Activities(request),
                runtime=_Runtime(self._signals),
                approval_timeout=timedelta(seconds=request.approval_timeout_seconds),
                verification=request.verification,
                observer=self._observe,
            )
        except MalformedRequest as error:
            raise ApplicationError(
                str(error), type="MalformedRequest", non_retryable=True
            ) from error

    @workflow.signal(name="decision_recorded")
    def decision_recorded(self, request_ref: str) -> None:
        """A wake-up only: it carries no decision and no authority."""
        self._signals.append(
            Signal(
                SignalKind.DECISION_RECORDED,
                workflow.info().workflow_id,
                request_ref,
            )
        )

    @workflow.query(name="lifecycle")
    def lifecycle(self) -> list[str]:
        """Internal read-only view; not the IC-AUTO-001 contract."""
        return list(self._lifecycle)

    @workflow.query(name=STATE_QUERY)
    def state(self) -> StateSnapshot:
        """Read-only; grants nothing and reports no outcome."""
        snapshot = StateSnapshot(
            workflow.info().run_id,
            DEFINITION_ID,
            DEFINITION_VERSION,
            self._lifecycle[-STATE_TAIL:],
            len(self._lifecycle) > STATE_TAIL,
        )
        if self._admitted is None:
            return snapshot
        binding, context = self._admitted.binding, self._admitted.context
        return replace(
            snapshot,
            environment_id=binding.environment_id,
            world_id=binding.world_id,
            action_id=binding.action_id,
            correlation_id=context.correlation_id,
            simulation_run_id=context.simulation_run_id,
            branch_id=context.branch_id,
        )

    @workflow.query(name=TRANSITIONS_QUERY)
    def history_transitions(self) -> list[dict[str, Any]]:
        """Full ordered transitions captured with deterministic workflow.now() timestamps."""
        return [dict(item) for item in self._transitions]


__all__ = [
    "REQUEST_APPROVAL",
    "STATE_QUERY",
    "STATE_TAIL",
    "TRANSITIONS_QUERY",
    "StateSnapshot",
    "SUBMIT",
    "VALIDATE",
    "VERIFY",
    "WORKFLOW_NAME",
    "ApprovalInput",
    "ProtectedActionInput",
    "ProtectedActionWorkflow",
    "SubmitInput",
    "ValidateInput",
    "ValidateOutput",
    "VerifyInput",
    "workflow_id_for",
    "workflow_id_for_identity",
]
