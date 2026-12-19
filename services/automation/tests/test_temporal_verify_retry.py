"""Opt-in bounded retry of the read-only VERIFY activity (WP-AUTO-002).

SDK test server, doubles and an uncached worker: component evidence only, not
TEST-AUTO-RESTART-001 acceptance, a real Core effect or a recovery-time measurement.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
from automation import OutcomeState as S
from automation import WorkflowState
from automation.model import MalformedRequest
from automation.temporal_activities import ProtectedActionActivities
from automation.temporal_workflow import (
    REQUEST_APPROVAL,
    SUBMIT,
    VALIDATE,
    VERIFY,
    WORKFLOW_NAME,
    ProtectedActionInput,
    ProtectedActionWorkflow,
    workflow_id_for,
)
from automation.workflow_context import ContextError
from temporal_server import Engine
from temporalio import activity
from temporalio.api.enums.v1 import EventType, RetryState
from temporalio.client import WorkflowExecutionStatus, WorkflowFailureError
from temporalio.converter import DataConverter
from temporalio.exceptions import ApplicationError, WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode
from temporalio.worker import Worker
from test_temporal_restart import finished, started, waiting
from test_temporal_workflow import WAITING, Run, live, now, outcome_of, request_for
from test_workflow import NARROW, Flow

ACTIVITIES = (VALIDATE, REQUEST_APPROVAL, SUBMIT, VERIFY)
RETRIES_SPENT = RetryState.RETRY_STATE_MAXIMUM_ATTEMPTS_REACHED


async def history_of(handle: Any) -> tuple[dict[str, int], dict[str, list[int]]]:
    """Per activity name: the scheduled attempt limit and the recorded attempts.

    This server records no start for a timed-out activity: see ``exhausted``.
    """
    names: dict[int, str] = {}
    limits: dict[str, int] = {}
    attempts: dict[str, list[int]] = {}
    for event in (await handle.fetch_history()).events:
        if event.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED:
            scheduled = event.activity_task_scheduled_event_attributes
            name = scheduled.activity_type.name
            names[event.event_id] = name
            limits[name] = scheduled.retry_policy.maximum_attempts
        elif event.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED:
            begun = event.activity_task_started_event_attributes
            name = names[begun.scheduled_event_id]
            attempts.setdefault(name, []).append(begun.attempt)
    return limits, attempts


async def exhausted(handle: Any) -> list[str]:
    """Activities that timed out with no attempt left."""
    names: dict[int, str] = {}
    out: list[str] = []
    for event in (await handle.fetch_history()).events:
        if event.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED:
            scheduled = event.activity_task_scheduled_event_attributes
            names[event.event_id] = scheduled.activity_type.name
        elif event.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_TIMED_OUT:
            timed_out = event.activity_task_timed_out_event_attributes
            assert timed_out.retry_state == RETRIES_SPENT
            out.append(names[timed_out.scheduled_event_id])
    return out


class Reads:
    """The Core effect port; each of the first ``hangs`` reads outlives its activity."""

    def __init__(self, flow: Flow, hangs: int) -> None:
        self.answer = flow.core
        self.hangs = hangs
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()
        flow.core = self  # pyright: ignore[reportAttributeAccessIssue]

    def find(self, request: Any) -> Any:
        self.calls += 1
        self.entered.set()
        if self.calls <= self.hangs:
            self.release.wait(60)
        return self.answer.find(request)


def test_an_input_recorded_without_the_field_means_one_attempt() -> None:
    old = asdict(request_for(live()))
    assert old.pop("verify_attempts") == 1

    async def decode() -> Any:
        payloads = await DataConverter.default.encode([old])
        decoded = await DataConverter.default.decode(payloads, [ProtectedActionInput])
        return decoded[0]

    assert asyncio.run(decode()).verify_attempts == 1
    assert request_for(live(), verify_attempts=2**31 - 1).verify_attempts == 2**31 - 1


MALFORMED = [0, -1, 1.5, 2.0, True, "2", None, 2**31]


@pytest.mark.parametrize("value", MALFORMED, ids=repr)
def test_a_malformed_count_is_refused_before_the_engine_is_asked(
    engine: Engine, value: object
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        with pytest.raises(ValueError, match="verify_attempts"):
            await run.start(verify_attempts=value)
        identity = workflow_id_for(run.flow.case.binding)
        with pytest.raises(RPCError) as missing:
            await run.client.get_workflow_handle(identity).describe()
        assert missing.value.status is RPCStatusCode.NOT_FOUND

    engine.run(scenario())


@pytest.mark.parametrize("value", MALFORMED, ids=repr)
def test_a_malformed_count_from_another_client_fails_the_workflow(
    engine: Engine, value: object
) -> None:
    """A raw payload through the real SDK decoding, past the start boundary."""

    async def scenario() -> None:
        run = Run(engine, live())
        raw = asdict(request_for(run.flow)) | {"verify_attempts": value}
        async with run.worker():
            handle = await run.client.start_workflow(
                WORKFLOW_NAME,
                raw,
                id=workflow_id_for(run.flow.case.binding),
                task_queue=run.queue,
            )
            with pytest.raises(WorkflowFailureError) as failure:
                await asyncio.wait_for(handle.result(), 20)
            described = await handle.describe()
            events = (await handle.fetch_history()).events
        cause = failure.value.cause
        assert isinstance(cause, ApplicationError) and cause.non_retryable
        assert cause.type == "ValueError" and "verify_attempts" in str(cause)
        assert described.status is WorkflowExecutionStatus.FAILED
        kinds = {e.event_type for e in events}
        assert EventType.EVENT_TYPE_WORKFLOW_TASK_FAILED not in kinds
        assert EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED not in kinds
        assert not run.flow.asked and run.flow.sends == 0

    engine.run(scenario())


@pytest.mark.parametrize(
    ("changes", "verify"), [({}, 1), ({"verify_attempts": 3}, 3)], ids=["default", "3"]
)
def test_only_verification_gets_more_than_one_attempt(
    engine: Engine, changes: dict[str, int], verify: int
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with run.worker():
            await run.start(**changes)
            await run.reached(WAITING)
            await run.decide()
            result = await run.result()
        assert result.state is WorkflowState.COMPLETED and run.flow.sends == 1
        limits, attempts = await history_of(run.handle)
        assert limits == dict.fromkeys(ACTIVITIES, 1) | {VERIFY: verify}
        assert attempts == dict.fromkeys(ACTIVITIES, [1])

    engine.run(scenario())


@pytest.mark.parametrize(
    ("verify_attempts", "state", "outcome", "recorded", "spent"),
    [
        (2, WorkflowState.COMPLETED, S.VERIFIED_SUCCESS, [2], []),
        (
            1,
            WorkflowState.MANUAL_INTERVENTION_REQUIRED,
            S.UNKNOWN_VERIFY_REQUIRED,
            None,
            [VERIFY],
        ),
    ],
    ids=["retry", "default"],
)
def test_a_worker_killed_in_verification_never_sends_again(
    engine: Engine,
    tmp_path: Path,
    verify_attempts: int,
    state: WorkflowState,
    outcome: S,
    recorded: list[int] | None,
    spent: list[str],
) -> None:
    async def scenario() -> None:
        handle, processes = await started(
            engine,
            tmp_path,
            activity_timeout_seconds=5.0,
            verify_attempts=verify_attempts,
        )
        with processes.worker("hang-in-verify"):
            await processes.until("ready-hang-in-verify")
            await waiting(handle)
            await handle.signal("decision_recorded", "req-1")
            await processes.until("reached")
            assert processes.sends == 1
        with processes.worker("replacement"):
            await processes.until("ready-replacement")
            result = await finished(handle)
        assert (result.state, result.outcome.state) == (state, outcome)
        assert result.sent and processes.sends == 1
        limits, attempts = await history_of(handle)
        assert (limits[SUBMIT], limits[REQUEST_APPROVAL]) == (1, 1)
        assert attempts[SUBMIT] == [1] and attempts.get(VERIFY) == recorded
        assert await exhausted(handle) == spent

    engine.run(scenario())


def test_exhausted_verification_attempts_end_unknown_without_a_resend(
    engine: Engine,
) -> None:
    async def scenario() -> None:
        run = Run(engine, live(NARROW))
        reads = Reads(run.flow, hangs=2)
        async with run.worker():
            await run.start(activity_timeout_seconds=2.0, verify_attempts=2)
            result = await run.result()
            reads.release.set()
        assert result.state is WorkflowState.MANUAL_INTERVENTION_REQUIRED
        assert outcome_of(result).state is S.UNKNOWN_VERIFY_REQUIRED
        assert reads.calls == 2 and run.flow.sends == 1
        _, attempts = await history_of(run.handle)
        assert await exhausted(run.handle) == [VERIFY] and attempts[SUBMIT] == [1]

    engine.run(scenario())


def test_cancellation_and_duplicates_during_a_retry_keep_one_send(
    engine: Engine,
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        reads = Reads(run.flow, hangs=1)
        async with run.worker():
            await run.start(activity_timeout_seconds=2.0, verify_attempts=2)
            await run.reached(WAITING)
            await run.decide()
            assert await asyncio.to_thread(reads.entered.wait, 30)
            await run.decide()
            with pytest.raises(WorkflowAlreadyStartedError):
                await run.start()
            await run.handle.cancel()
            result = await run.result()
            reads.release.set()
        assert result.state is WorkflowState.COMPLETED and result.cancel_requested
        assert outcome_of(result).state is S.VERIFIED_SUCCESS
        assert reads.calls == 2 and run.flow.sends == 1

    engine.run(scenario())


@pytest.mark.parametrize(
    ("error", "ran"),
    [(ContextError, 1), (MalformedRequest, 1), (RuntimeError, 3)],
    ids=["context", "malformed", "other"],
)
def test_an_error_a_new_read_cannot_cure_is_not_retried(
    engine: Engine, error: Callable[[str], Exception], ran: int
) -> None:
    calls: list[int] = []

    @activity.defn(name=VERIFY)
    async def verify(_request: Any) -> None:
        calls.append(activity.info().attempt)
        raise error("/request")

    async def scenario() -> None:
        run = Run(engine, live(NARROW))
        bound = ProtectedActionActivities(
            run.flow.activities(), clock=now, worker_identity="stub-worker"
        )
        activities = [bound.validate, bound.request_approval, bound.submit, verify]
        async with Worker(
            run.client,
            task_queue=run.queue,
            workflows=[ProtectedActionWorkflow],
            activities=activities,
            max_cached_workflows=0,
        ):
            await run.start(verify_attempts=3)
            result = await run.result()
        assert result.state is WorkflowState.MANUAL_INTERVENTION_REQUIRED
        assert calls == list(range(1, ran + 1)) and run.flow.sends == 1

    engine.run(scenario())
