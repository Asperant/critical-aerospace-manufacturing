"""The protected-action workflow on the SDK's test server (TEST-AUTO-WORKFLOW).

Activities run the real gate, guard and effect check over test doubles. Every
finished history is replayed. This is not the shared server, not DEP-095 and not an
end-to-end acceptance run.
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from automation import (
    ActionBinding,
    EffectRequest,
    OutcomeState,
    PolicyFact,
    VerificationPolicy,
    WorkflowEndReason,
    WorkflowResult,
    WorkflowState,
)
from automation.activity_context import ActivityContext, current
from automation.outcome import Attempt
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
from automation.worker import build_worker, start_protected_action
from automation.workflow import SubmitReport
from automation.workflow_context import WorkflowContext
from cap_contracts.envelope import SimulationTime
from doubles import binding_for
from temporal_server import Engine
from temporalio.api.enums.v1 import EventType
from temporalio.client import WorkflowExecutionStatus, WorkflowFailureError
from temporalio.exceptions import ApplicationError, WorkflowAlreadyStartedError
from temporalio.worker import Replayer, Worker
from test_outcome import Script
from test_workflow import NARROW, NOT_FOUND, Flow

W = WorkflowState
S = OutcomeState
E = WorkflowEndReason
WAITING = "WAITING:WAITING_FOR_APPROVAL"


def now() -> datetime:
    return datetime.now(UTC)


def live(variant: str | None = None) -> Flow:
    """The workflow-design doubles with an approval that is valid today, for an
    action of their own: the engine refuses a second instance of one action."""
    flow = Flow(variant)
    action = f"act-{uuid.uuid4().hex[:12]}"
    flow.case.binding = binding_for(flow.case.command, action_id=action)
    flow.case.change(
        "approval",
        approved_at=now() - timedelta(minutes=10),
        expires_at=now() + timedelta(minutes=50),
        action_ids=(action,),
    )
    return flow


def request_for(flow: Flow, **changes: Any) -> ProtectedActionInput:
    command = flow.case.command
    fields: dict[str, Any] = {
        "context": WorkflowContext(
            flow.case.binding.world_id,
            command["correlation_id"],
            "cause-of-workflow",
            "trace-1",
            utc_time=now(),
        ),
        "binding": flow.case.binding,
        "command": command,
        "approval_timeout_seconds": 1800.0,
        "verification": VerificationPolicy(3, (1.0, 2.0)),
        "activity_timeout_seconds": 30.0,
        "submit_timeout_seconds": 30.0,
    }
    return ProtectedActionInput(**(fields | changes))


class Run:
    def __init__(self, engine: Engine, flow: Flow) -> None:
        self.client = engine.env.client
        self.flow = flow
        self.queue = f"q-{uuid.uuid4()}"
        self.handle: Any = None

    def worker(self) -> Worker:
        return build_worker(
            self.client,
            task_queue=self.queue,
            activities=self.flow.activities(),
            clock=now,
        )

    async def start(self, **changes: Any) -> None:
        self.handle = await start_protected_action(
            self.client, request_for(self.flow, **changes), task_queue=self.queue
        )

    async def reached(self, state: str, times: int = 1) -> None:
        for _ in range(400):
            seen = await self.handle.query(ProtectedActionWorkflow.lifecycle)
            if seen.count(state) >= times:
                return
            await asyncio.sleep(0.025)
        raise AssertionError(f"workflow never reached {state}")

    async def decide(self, ref: str = "req-1") -> None:
        await self.handle.signal(ProtectedActionWorkflow.decision_recorded, ref)

    async def result(self) -> WorkflowResult:
        value = await self.handle.result()
        history = await self.handle.fetch_history()
        await Replayer(workflows=[ProtectedActionWorkflow]).replay_workflow(history)
        return value


def outcome_of(result: WorkflowResult) -> Any:
    assert result.outcome is not None
    return result.outcome


def assert_not_sent(run: Run, result: WorkflowResult, state: W, reason: E) -> None:
    assert (result.state, result.end_reason) == (state, reason)
    assert result.outcome is None and result.sent is False and run.flow.sends == 0


class Gate:
    """Holds the submit inside the activity until the test lets it go."""

    def __init__(self, flow: Flow) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        flow.case.submitter.before_return = self._wait

    def _wait(self) -> None:
        self.entered.set()
        self.release.wait(60)

    async def reached(self) -> None:
        assert await asyncio.to_thread(self.entered.wait, 30)


@pytest.mark.parametrize("simulated", [False, True], ids=["utc", "simulation"])
def test_an_approved_action_completes_and_restores_its_context(
    engine: Engine, simulated: bool
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        seen: list[ActivityContext | None] = []
        run.flow.case.submitter.before_return = lambda: seen.append(current())
        instant = now()
        time_fields: dict[str, Any] = {"utc_time": instant}
        expected_time: datetime | SimulationTime = instant
        if simulated:
            time_fields = {
                "utc_time": None,
                "simulation_seconds": 12.5,
                "simulation_run_id": "run-1",
            }
            expected_time = SimulationTime(12.5, "run-1")
        carried = context_for(
            run.flow,
            causation_id="cause-of-workflow",
            branch_id="branch-primary",
            **time_fields,
        )
        async with run.worker():
            await run.start(context=carried)
            await run.reached(WAITING)
            await run.decide()
            result = await run.result()
        assert result.state is W.COMPLETED and outcome_of(result).effect_verified
        assert run.flow.sends == 1 and len(run.flow.asked) == 1
        context = seen[0]
        assert context is not None
        assert context.workflow_id == workflow_id_for(run.flow.case.binding)
        assert context.action_id == run.flow.case.binding.action_id
        assert context.world_id == "primary"
        assert context.correlation_id == run.flow.case.command["correlation_id"]
        assert context.causation_id == "cause-of-workflow"
        assert run.flow.case.command["causation_id"] is None  # a different hop
        assert context.activity_type == "cap.automation.submit" and context.run_id
        assert context.worker_identity == run.client.identity
        assert context.branch_id == "branch-primary"
        assert type(context.time) is type(expected_time)
        assert context.time == expected_time
        assert context.task_queue == run.queue
        history = await run.handle.fetch_history()
        identities = {
            event.activity_task_started_event_attributes.identity
            for event in history.events
            if event.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED
        }
        assert identities == {context.worker_identity}

    engine.run(scenario())


def test_an_omitted_branch_stays_none_in_the_submit_activity(engine: Engine) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        seen: list[ActivityContext | None] = []
        run.flow.case.submitter.before_return = lambda: seen.append(current())
        async with run.worker():
            await run.start()
            await run.reached(WAITING)
            await run.decide()
            await run.result()
        assert run.flow.sends == 1
        assert seen[0] is not None and seen[0].branch_id is None

    engine.run(scenario())


class Recorded:
    """The real guard activities, noting the context each one is restored with."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.seen: list[tuple[str, ActivityContext | None]] = []

    async def validate(
        self, binding: ActionBinding, command: Mapping[str, Any]
    ) -> PolicyFact | None:
        self.seen.append((VALIDATE, current()))
        return await self._inner.validate(binding, command)

    async def request_approval(self, binding: ActionBinding) -> str:
        self.seen.append((REQUEST_APPROVAL, current()))
        return await self._inner.request_approval(binding)

    async def submit(
        self,
        binding: ActionBinding,
        command: Mapping[str, Any],
        *,
        approval_required: bool,
        now: Any,
    ) -> SubmitReport:
        self.seen.append((SUBMIT, current()))
        return await self._inner.submit(
            binding, command, approval_required=approval_required, now=now
        )

    async def verify(self, request: EffectRequest) -> Attempt:
        self.seen.append((VERIFY, current()))
        return await self._inner.verify(request)


@pytest.mark.parametrize(
    "branch", ["branch-primary", None], ids=["branch", "no-branch"]
)
@pytest.mark.parametrize("simulated", [False, True], ids=["utc", "simulation"])
def test_every_activity_is_restored_with_the_carried_branch_and_time(
    engine: Engine, simulated: bool, branch: str | None
) -> None:
    """The workflow-to-activity round trip, through real Temporal payloads, for each of
    the four activities: the carried branch (or its absence) and the time as a UTC
    instant or ``SimulationTime``, never converted into the other kind."""

    async def scenario() -> None:
        run = Run(engine, live())
        instant = now()
        time_fields: dict[str, Any] = {"utc_time": instant}
        expected_time: datetime | SimulationTime = instant
        if simulated:
            time_fields = {
                "utc_time": None,
                "simulation_seconds": 7.25,
                "simulation_run_id": "run-2",
            }
            expected_time = SimulationTime(7.25, "run-2")
        carried = context_for(run.flow, branch_id=branch, **time_fields)
        recorded = Recorded(run.flow.activities())
        worker = build_worker(
            run.client, task_queue=run.queue, activities=recorded, clock=now
        )
        async with worker:
            await run.start(context=carried)
            await run.reached(WAITING)
            await run.decide()
            result = await run.result()
        assert result.state is W.COMPLETED and outcome_of(result).effect_verified
        names = [name for name, _ in recorded.seen]
        assert {VALIDATE, REQUEST_APPROVAL, SUBMIT, VERIFY} <= set(names)
        for name, context in recorded.seen:
            assert context is not None, name
            assert context.activity_type == name
            assert context.branch_id == branch, name
            assert type(context.time) is type(expected_time), name
            assert context.time == expected_time, name
            assert context.world_id == carried.world_id
            assert context.correlation_id == carried.correlation_id
            assert context.workflow_id == workflow_id_for(run.flow.case.binding)
        assert len({context.run_id for _, context in recorded.seen if context}) == 1

    engine.run(scenario())


def test_activity_context_keeps_legacy_positional_construction() -> None:
    context = ActivityContext(
        "DEMO-WORLD",
        "env",
        "action",
        "correlation",
        None,
        "trace",
        now(),
        "workflow",
        "run",
        "activity",
        "type",
        "queue",
        "worker",
    )

    assert context.branch_id is None


def test_early_duplicate_and_foreign_wake_ups_send_nothing_extra(
    engine: Engine,
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        facts = run.flow.case.providers.facts
        genuine, facts["approval"] = facts["approval"], None
        async with run.worker():
            await run.start()
            await run.reached(WAITING)
            await run.decide("req-other")
            await run.decide()
            await run.reached(WAITING, 2)
            assert run.flow.sends == 0
            facts["approval"] = genuine
            for _ in range(3):
                await run.decide()
            result = await run.result()
        assert result.state is W.COMPLETED and run.flow.sends == 1
        assert len(run.flow.asked) == 1 and len(result.submit_policy_revisions) == 2

    engine.run(scenario())


def test_the_approval_deadline_is_a_durable_timer_that_wake_ups_keep(
    engine: Engine,
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with run.worker():
            await run.start()
            await run.reached(WAITING)
            await engine.env.sleep(timedelta(minutes=10))
            await run.decide("req-other")
            result = await run.result()
        assert_not_sent(run, result, W.CANCELLED, E.APPROVAL_WAIT_EXPIRED)
        assert result.ignored_signals == 1
        events = (await run.handle.fetch_history()).events
        waits = [
            e.timer_started_event_attributes.start_to_fire_timeout.ToTimedelta()
            for e in events
            if e.HasField("timer_started_event_attributes")
        ]
        fired = [e for e in events if e.HasField("timer_fired_event_attributes")]
        waited = fired[-1].event_time.ToDatetime() - events[0].event_time.ToDatetime()
        # The second timer is only what was left of the same deadline.
        assert len(waits) == 2 and waits[1] <= timedelta(minutes=20)
        assert timedelta(minutes=30) <= waited < timedelta(minutes=31)

    engine.run(scenario())


def test_engine_cancellation_before_a_send_stops_without_an_action_outcome(
    engine: Engine,
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with run.worker():
            await run.start()
            await run.reached(WAITING)
            await run.handle.cancel()
            result = await run.result()
            described = await run.handle.describe()
        assert_not_sent(run, result, W.CANCELLED, E.CANCEL_REQUESTED)
        assert result.cancel_requested
        assert described.status is WorkflowExecutionStatus.COMPLETED

    engine.run(scenario())


@pytest.mark.parametrize(
    ("found_effect", "state", "outcome"),
    [
        (True, W.COMPLETED, S.VERIFIED_SUCCESS),
        (False, W.MANUAL_INTERVENTION_REQUIRED, S.UNKNOWN_VERIFY_REQUIRED),
    ],
    ids=["effect-found", "effect-unknown"],
)
def test_engine_cancellation_after_a_possible_send_still_reconciles(
    engine: Engine, found_effect: bool, state: W, outcome: S
) -> None:
    async def scenario() -> None:
        run = Run(engine, live(NARROW))
        if not found_effect:
            run.flow.core = Script(NOT_FOUND)
        gate = Gate(run.flow)
        async with run.worker():
            await run.start()
            await gate.reached()
            await run.handle.cancel()
            gate.release.set()
            result = await run.result()
        assert (result.state, outcome_of(result).state) == (state, outcome)
        assert result.cancel_requested and result.sent and run.flow.sends == 1
        assert result.end_reason is None

    engine.run(scenario())


@pytest.mark.parametrize(
    ("found_effect", "state"),
    [(True, W.COMPLETED), (False, W.MANUAL_INTERVENTION_REQUIRED)],
    ids=["effect-found", "effect-unknown"],
)
def test_a_submit_that_times_out_is_possibly_sent_and_never_repeated(
    engine: Engine, found_effect: bool, state: W
) -> None:
    async def scenario() -> None:
        run = Run(engine, live(NARROW))
        if not found_effect:
            run.flow.core = Script(NOT_FOUND)
        gate = Gate(run.flow)
        async with run.worker():
            await run.start(submit_timeout_seconds=2.0)
            await gate.reached()
            result = await run.result()
            gate.release.set()
        assert result.state is state and result.sent is None
        assert outcome_of(result).core_outcome == "UNRESOLVED"
        assert run.flow.sends == 1

    engine.run(scenario())


@pytest.mark.parametrize("later", [timedelta(0), timedelta(hours=2)], ids=["0h", "2h"])
def test_a_late_submit_is_judged_at_the_time_it_runs(
    engine: Engine, later: timedelta
) -> None:
    """The workflow schedules the submit while the approval is valid and no
    activity worker is running. TEST CLOCK: the worker that then runs it reads a
    UTC clock ``later`` ahead. The server cannot skip time while an activity is
    pending, so the delay is applied at the boundary that judges it."""

    async def scenario() -> None:
        run = Run(engine, live())
        offset = [timedelta(0)]
        bound = ProtectedActionActivities(
            run.flow.activities(),
            clock=lambda: now() + offset[0],
            worker_identity=run.client.identity,
        )
        workflows = Worker(
            run.client,
            task_queue=run.queue,
            workflows=[ProtectedActionWorkflow],
            max_cached_workflows=0,
        )
        async with workflows:
            first = Worker(run.client, task_queue=run.queue, activities=bound.all())
            async with first:
                await run.start()
                await run.reached(WAITING)
            await run.decide()
            await run.reached("RUNNING", 2)
            offset[0] = later
            second = Worker(run.client, task_queue=run.queue, activities=bound.all())
            async with second:
                result = await run.result()
        if not later:
            assert result.state is W.COMPLETED and run.flow.sends == 1
            return
        assert_not_sent(run, result, W.CANCELLED, E.APPROVAL_NOT_SATISFIED)
        assert [r.value for r in result.guard_reasons] == ["APPROVAL_EXPIRED"]

    engine.run(scenario())


def refused(change: Callable[[Flow], dict[str, Any]], engine: Engine) -> str:
    async def scenario() -> str:
        run = Run(engine, live())
        async with run.worker():
            await run.start(**change(run.flow))
            with pytest.raises(WorkflowFailureError) as failure:
                await run.handle.result()
        assert not run.flow.asked and run.flow.sends == 0
        assert run.flow.contexts.calls == 0
        cause = failure.value.cause
        assert isinstance(cause, ApplicationError)
        return str(cause.type)

    return engine.run(scenario())


def context_for(flow: Flow, **changes: Any) -> WorkflowContext:
    fields: dict[str, Any] = {
        "world_id": flow.case.binding.world_id,
        "correlation_id": flow.case.command["correlation_id"],
        "causation_id": None,
        "trace_id": "trace-1",
        "utc_time": now(),
    }
    return WorkflowContext(**(fields | changes))


@pytest.mark.parametrize(
    "changes",
    [{"correlation_id": "corr-other"}, {"world_id": "world-other"}],
    ids=["correlation", "world"],
)
def test_a_context_that_does_not_match_the_action_runs_nothing(
    engine: Engine, changes: dict[str, str]
) -> None:
    kind = refused(lambda f: {"context": context_for(f, **changes)}, engine)
    assert kind == "ContextError"


def test_a_command_that_is_not_the_bound_one_runs_nothing(engine: Engine) -> None:
    kind = refused(
        lambda f: {"command": f.case.command | {"hold_reason": "another"}}, engine
    )
    assert kind == "MalformedRequest"


def test_the_engine_allows_one_instance_per_action(engine: Engine) -> None:
    async def scenario() -> None:
        run = Run(engine, live(NARROW))
        async with run.worker():
            await run.start()
            with pytest.raises(WorkflowAlreadyStartedError):
                await run.start()
            await run.result()
            with pytest.raises(WorkflowAlreadyStartedError):
                await run.start()  # nor after it finished
            other = await run.client.start_workflow(
                WORKFLOW_NAME,
                request_for(run.flow),
                result_type=WorkflowResult,
                id="not-the-action-id",
                task_queue=run.queue,
            )
            with pytest.raises(WorkflowFailureError):
                await other.result()
        assert run.flow.sends == 1

    engine.run(scenario())


def test_an_unrepresentable_deadline_fails_once_before_activities(
    engine: Engine,
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with run.worker():
            await run.start(activity_timeout_seconds=1e12)
            with pytest.raises(WorkflowFailureError):
                await run.handle.result()
            history = await run.handle.fetch_history()
        assert run.flow.sends == 0 and run.flow.asked == []
        assert all(
            event.event_type != EventType.EVENT_TYPE_WORKFLOW_TASK_FAILED
            for event in history.events
        )
        await Replayer(workflows=[ProtectedActionWorkflow]).replay_workflow(history)

    engine.run(scenario())
