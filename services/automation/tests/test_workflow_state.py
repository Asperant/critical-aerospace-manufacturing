"""The IC-AUTO-001 reader over runs on the SDK's test server.

Activities are the workflow-design doubles. This is component evidence for the read
itself, not a live status source, the shared server or acceptance.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from automation import VerificationPolicy, WorkflowEndReason, WorkflowState
from automation.temporal_workflow import (
    STATE_TAIL,
    WORKFLOW_NAME,
    ProtectedActionWorkflow,
    StateSnapshot,
    workflow_id_for,
    workflow_id_for_identity,
)
from automation.workflow import DEFINITION_ID, DEFINITION_VERSION, WorkflowResult
from automation.workflow_context import WorkflowContext
from automation.workflow_state import (
    WORKFLOW_STATE_CONTRACT,
    WorkflowStateError,
    read_workflow_state,
)
from cap_contracts.boundary import BoundaryValidator
from cap_contracts.registry import Registry
from doubles import ROOT
from temporal_server import Engine
from temporalio import workflow
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.worker import UnsandboxedWorkflowRunner, Worker
from test_outcome import Script
from test_temporal_workflow import WAITING, Run, live, now, request_for
from test_workflow import NARROW, NOT_FOUND

VALIDATOR = BoundaryValidator(
    Registry.load(ROOT / "packages" / "contracts" / "registry").get(
        WORKFLOW_STATE_CONTRACT
    ),
    ROOT,
)
TIMER = "WAITING:WAITING_FOR_TIMER"
PATIENT = timedelta(seconds=60)


async def read(
    run: Run, client: Client | None = None, timeout: timedelta = PATIENT
) -> dict[str, Any]:
    """The record for the run's action, validated against the published contract."""
    binding = run.flow.case.binding
    found = await read_workflow_state(
        client or run.client,
        environment_id=binding.environment_id,
        world_id=binding.world_id,
        action_id=binding.action_id,
        clock=now,
        timeout=timeout,
    )
    assert found is not None
    record = found.record()
    VALIDATOR.validate(record, role="producer")
    assert record["workflow_id"] == workflow_id_for(binding)
    return record


def identity(record: dict[str, Any]) -> tuple[Any, ...]:
    names = ("environment_id", "world_id", "action_id", "correlation_id")
    return tuple(record[name] for name in names)


def admitted(run: Run) -> tuple[Any, ...]:
    binding = run.flow.case.binding
    correlation = run.flow.case.command["correlation_id"]
    return (binding.environment_id, binding.world_id, binding.action_id, correlation)


def test_a_waiting_run_is_current_and_its_result_is_the_only_end(
    engine: Engine,
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with run.worker():
            await run.start()
            await run.reached(WAITING)
            waiting = await read(run)
            await run.decide()
            result = await run.result()
            done = await read(run)
        assert waiting["observation"] == "CURRENT"
        assert (waiting["engine_status"], waiting["state"]) == ("RUNNING", "WAITING")
        assert waiting["wait_reason"] == "WAITING_FOR_APPROVAL"
        assert waiting["outcome"] is None and waiting["end_reason"] is None
        assert identity(waiting) == admitted(run)
        assert waiting["run_id"] == done["run_id"] == run.handle.result_run_id
        assert (done["observation"], done["state"]) == ("TERMINAL", "COMPLETED")
        assert result.outcome is not None
        assert done["outcome"] == result.outcome.record()
        assert [s["state"] for s in done["lifecycle"]] == [
            entry.partition(":")[0] for entry in result.lifecycle
        ]

    engine.run(scenario())


def test_a_verification_timer_then_an_unknown_effect(engine: Engine) -> None:
    async def scenario() -> None:
        run = Run(engine, live(NARROW))
        run.flow.core = Script(NOT_FOUND)
        async with run.worker():
            await run.start(verification=VerificationPolicy(2, (300.0,)))
            await run.reached(TIMER)
            waiting = await read(run)
            await run.result()
            done = await read(run)
        assert (waiting["observation"], waiting["wait_reason"]) == (
            "CURRENT",
            "WAITING_FOR_TIMER",
        )
        assert done["state"] == "MANUAL_INTERVENTION_REQUIRED"
        assert done["outcome"]["state"] == "UNKNOWN_VERIFY_REQUIRED"
        assert done["outcome"]["effect_verified"] is False

    engine.run(scenario())


def test_a_never_sent_run_ends_with_a_reason_and_no_outcome(engine: Engine) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with run.worker():
            await run.start()
            await run.result()
            done = await read(run)
        assert (done["observation"], done["state"], done["end_reason"]) == (
            "TERMINAL",
            "CANCELLED",
            "APPROVAL_WAIT_EXPIRED",
        )
        assert done["outcome"] is None and identity(done) == admitted(run)

    engine.run(scenario())


def test_refused_input_has_no_state_and_no_identity(engine: Engine) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        other = WorkflowContext("primary", "corr-other", None, "t-1", utc_time=now())
        async with run.worker():
            await run.start(context=other)
            with pytest.raises(Exception, match="Workflow execution failed"):
                await run.handle.result()
            record = await read(run)
        assert (record["observation"], record["engine_status"]) == (
            "UNAVAILABLE",
            "FAILED",
        )
        assert record["state"] is None and record["outcome"] is None
        assert identity(record) == (None, None, None, None)

    engine.run(scenario())


def test_a_terminated_run_shows_only_its_last_observed_wait(engine: Engine) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with run.worker():
            await run.start()
            await run.reached(WAITING)
            await run.handle.terminate()
            record = await read(run)
        assert (record["observation"], record["engine_status"]) == (
            "LAST_OBSERVED",
            "TERMINATED",
        )
        assert (record["state"], record["wait_reason"]) == (
            "WAITING",
            "WAITING_FOR_APPROVAL",
        )
        assert record["outcome"] is None and record["end_reason"] is None

    engine.run(scenario())


def test_without_a_worker_the_status_is_all_there_is_until_a_result_exists(
    engine: Engine,
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with run.worker():
            await run.start()
            await run.reached(WAITING)
        unasked = await read(run, timeout=timedelta(seconds=3))
        async with run.worker():
            await run.decide()
            await run.result()
        done = await read(run, timeout=timedelta(seconds=3))
        assert (unasked["observation"], unasked["engine_status"]) == (
            "UNAVAILABLE",
            "RUNNING",
        )
        assert unasked["state"] is None and unasked["definition_id"] is None
        # The result is in history; identity needs the run, and is not copied over.
        assert (done["observation"], done["state"]) == ("TERMINAL", "COMPLETED")
        assert identity(done) == (None, None, None, None)
        assert done["outcome"]["action_id"] == run.flow.case.binding.action_id

    engine.run(scenario())


@workflow.defn(name=WORKFLOW_NAME)
class WithoutStateQuery:
    """A worker from before the query, waiting for ever."""

    @workflow.run
    async def run(self) -> None:
        await workflow.wait_condition(lambda: False)


def test_a_worker_without_the_query_gives_no_state(engine: Engine) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with Worker(
            run.client,
            task_queue=run.queue,
            workflows=[WithoutStateQuery],
            workflow_runner=UnsandboxedWorkflowRunner(),
        ):
            handle = await run.client.start_workflow(
                WORKFLOW_NAME,
                id=workflow_id_for(run.flow.case.binding),
                task_queue=run.queue,
            )
            record = await read(run)
            await handle.terminate()
        assert (record["observation"], record["engine_status"]) == (
            "UNAVAILABLE",
            "RUNNING",
        )
        assert record["state"] is None

    engine.run(scenario())


class Meddling:
    """The real client, with its answers changed or something happening after one."""

    def __init__(
        self,
        client: Client,
        after: Callable[[], Awaitable[None]] | None = None,
        change: dict[str, Any] | None = None,
        described: tuple[int, dict[str, Any]] | None = None,
        ended: Callable[[WorkflowResult], dict[str, Any]] | None = None,
    ) -> None:
        self.client, self.after, self.change = client, after, change
        #: From this ``describe`` call on, these fields are different.
        self.described, self.describes = described, 0
        self.ended = ended

    def get_workflow_handle(self, *args: Any, **kwargs: Any) -> Any:
        return _Handle(self, self.client.get_workflow_handle(*args, **kwargs))


class _Handle:
    def __init__(self, owner: Meddling, handle: Any) -> None:
        self._owner, self._handle = owner, handle

    def __getattr__(self, name: str) -> Any:
        return getattr(self._handle, name)

    async def describe(self, *args: Any, **kwargs: Any) -> Any:
        real = await self._handle.describe(*args, **kwargs)
        self._owner.describes += 1
        fields = {n: getattr(real, n) for n in ("id", "run_id", "workflow_type")}
        fields["status"] = real.status
        if self._owner.described and self._owner.describes >= self._owner.described[0]:
            fields |= self._owner.described[1]
        return SimpleNamespace(**fields)

    async def result(self, *args: Any, **kwargs: Any) -> Any:
        real = await self._handle.result(*args, **kwargs)
        if self._owner.ended is None:
            return real
        return replace(real, **self._owner.ended(real))

    async def query(self, *args: Any, **kwargs: Any) -> Any:
        answer = await self._handle.query(*args, **kwargs)
        after, self._owner.after = self._owner.after, None
        if after is not None:
            await after()
        if self._owner.change is not None:
            return replace(answer, **self._owner.change)
        return answer


@pytest.mark.parametrize("ending", ["terminated", "completed"])
def test_a_run_that_closes_while_being_read_is_not_reported_as_current(
    engine: Engine, ending: str
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())

        async def close() -> None:
            if ending == "terminated":
                await run.handle.terminate()
                return
            await run.decide()
            await run.handle.result()

        async with run.worker():
            await run.start()
            await run.reached(WAITING)
            record = await read(run, cast(Client, Meddling(run.client, close)))
        if ending == "terminated":
            assert record["observation"] == "LAST_OBSERVED"
            assert record["engine_status"] == "TERMINATED" and record["outcome"] is None
        else:
            assert (record["observation"], record["state"]) == (
                "TERMINAL",
                "COMPLETED",
            )
            assert record["outcome"]["state"] == "VERIFIED_SUCCESS"

    engine.run(scenario())


NOBODY = dict.fromkeys(("environment_id", "world_id", "action_id"))


@pytest.mark.parametrize(
    "change",
    [
        {"action_id": "act-other"},
        {"run_id": "other"},
        {"world_id": None},
        NOBODY | {"correlation_id": None},  # a state with no admitted identity
        {"definition_version": 2},
    ],
    ids=["action", "run", "partial-identity", "state-without-identity", "definition"],
)
def test_an_answer_naming_another_action_or_run_is_refused(
    engine: Engine, change: dict[str, Any]
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with run.worker():
            await run.start()
            await run.reached(WAITING)
            with pytest.raises(WorkflowStateError):
                await read(run, cast(Client, Meddling(run.client, change=change)))
            await run.handle.terminate()  # an open run would hold the shared server

    engine.run(scenario())


@pytest.mark.parametrize(
    ("call", "change"),
    [
        (1, {"id": "cap-action-other"}),
        (1, {"workflow_type": "other"}),
        (1, {"run_id": ""}),
        (2, {"id": "cap-action-other"}),
        (2, {"workflow_type": "other"}),
        (2, {"run_id": "other"}),
    ],
)
def test_a_description_of_another_run_is_refused_before_its_status_is_used(
    engine: Engine, call: int, change: dict[str, Any]
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with run.worker():
            await run.start()
            await run.reached(WAITING)
            meddling = Meddling(run.client, described=(call, change))
            with pytest.raises(WorkflowStateError):
                await read(run, cast(Client, meddling))
            await run.handle.terminate()

    engine.run(scenario())


@pytest.mark.parametrize(
    "ended",
    [
        lambda r: {"state": WorkflowState.FAILED},
        lambda r: {"lifecycle": (*r.lifecycle, "RUNNING")},
        lambda r: {"lifecycle": ()},
        lambda r: {"outcome": None},
        lambda r: {"end_reason": WorkflowEndReason.CANCEL_REQUESTED},
        lambda r: {"state": WorkflowState.FAILED, "lifecycle": ("FAILED",)},
        lambda r: {"definition_version": 2},
        lambda r: {"workflow_id": "cap-action-other"},
        lambda r: {"lifecycle": ("COMPLETED",)},  # not what the run itself says
    ],
    ids=[
        "state-not-last",
        "lifecycle-goes-on",
        "no-lifecycle",
        "no-outcome-no-reason",
        "outcome-and-reason",
        "verified-but-failed",
        "other-definition",
        "other-workflow",
        "answer-differs",
    ],
)
def test_a_result_that_contradicts_itself_is_refused(
    engine: Engine, ended: Callable[[WorkflowResult], dict[str, Any]]
) -> None:
    async def scenario() -> None:
        run = Run(engine, live(NARROW))
        async with run.worker():
            await run.start()
            await run.result()
            with pytest.raises(WorkflowStateError):
                await read(run, cast(Client, Meddling(run.client, ended=ended)))

    engine.run(scenario())


def test_a_reused_workflow_id_is_read_as_its_latest_run(engine: Engine) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with run.worker():
            await run.start()
            await run.reached(WAITING)
            first = await read(run)
            await run.handle.terminate()
            # Outside the start helper, which refuses a second instance.
            run.handle = await run.client.start_workflow(
                WORKFLOW_NAME,
                request_for(run.flow),
                result_type=WorkflowResult,
                id=workflow_id_for(run.flow.case.binding),
                task_queue=run.queue,
            )
            await run.reached(WAITING)
            second = await read(run)
            await run.handle.terminate()
        assert second["run_id"] == run.handle.result_run_id != first["run_id"]
        assert second["observation"] == "CURRENT"

    engine.run(scenario())


def test_the_query_keeps_only_the_newest_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(workflow, "info", lambda: SimpleNamespace(run_id="run-1"))
    instance = ProtectedActionWorkflow()
    entries = [f"entry-{n}" for n in range(STATE_TAIL + 5)]
    instance._lifecycle.extend(entries)
    snapshot = instance.state()
    assert snapshot.lifecycle == entries[-STATE_TAIL:]
    assert snapshot.lifecycle_truncated
    instance._lifecycle[:] = entries[:STATE_TAIL]
    assert not instance.state().lifecycle_truncated


class Injected:
    """A client with one run whose answers are given, for shapes slow to produce."""

    def __init__(
        self,
        workflow_id: str,
        status: WorkflowExecutionStatus,
        snapshot: StateSnapshot,
        result: WorkflowResult | None = None,
    ) -> None:
        self.description = SimpleNamespace(
            id=workflow_id,
            run_id=snapshot.run_id,
            workflow_type=WORKFLOW_NAME,
            status=status,
        )
        self.snapshot, self.ended = snapshot, result

    def get_workflow_handle(self, *args: Any, **kwargs: Any) -> Any:
        return self

    async def describe(self, **kwargs: Any) -> Any:
        return self.description

    async def query(self, *args: Any, **kwargs: Any) -> Any:
        return self.snapshot

    async def result(self, **kwargs: Any) -> Any:
        return self.ended


@pytest.mark.parametrize("closed", [False, True], ids=["running", "completed"])
def test_a_long_lifecycle_is_read_as_its_newest_entries(closed: bool) -> None:
    identity = ("env-int-1", "primary", "act-long")
    workflow_id = workflow_id_for_identity(*identity)
    woken = ("RUNNING", WAITING) * 33
    ending = ("CANCELLED",) if closed else ()
    lifecycle = ("CREATED", "RUNNING", WAITING, *woken, *ending)
    snapshot = StateSnapshot(
        "run-1",
        DEFINITION_ID,
        DEFINITION_VERSION,
        list(lifecycle[-STATE_TAIL:]),
        True,
        *identity,
        correlation_id="corr-1",
    )
    result = WorkflowResult(
        workflow_id,
        DEFINITION_ID,
        DEFINITION_VERSION,
        WorkflowState.CANCELLED,
        None,
        WorkflowEndReason.APPROVAL_WAIT_EXPIRED,
        lifecycle,
        "policy-1",
        (),
        False,
        False,
        (),
        0,
    )
    status = WorkflowExecutionStatus.RUNNING
    if closed:
        status = WorkflowExecutionStatus.COMPLETED
    client = Injected(workflow_id, status, snapshot, result if closed else None)
    found = asyncio.run(
        read_workflow_state(
            cast(Client, client),
            environment_id=identity[0],
            world_id=identity[1],
            action_id=identity[2],
            clock=now,
            timeout=PATIENT,
        )
    )
    assert found is not None
    record = found.record()
    VALIDATOR.validate(record, role="producer")
    assert len(lifecycle) > STATE_TAIL == len(record["lifecycle"])
    assert record["lifecycle_truncated"] is True
    assert record["observation"] == ("TERMINAL" if closed else "CURRENT")
    assert record["state"] == ("CANCELLED" if closed else "WAITING")


def test_an_unknown_action_is_not_found_and_bad_arguments_are_refused(
    engine: Engine,
) -> None:
    async def scenario() -> None:
        arguments: dict[str, Any] = {
            "environment_id": "env-int-1",
            "world_id": "primary",
            "action_id": f"act-{uuid.uuid4()}",
            "clock": now,
            "timeout": PATIENT,
        }
        async with asyncio.timeout(60):
            client = engine.env.client
            assert await read_workflow_state(client, **arguments) is None
            for bad in ({"action_id": " "}, {"timeout": timedelta(0)}):
                with pytest.raises(ValueError):
                    await read_workflow_state(client, **(arguments | bad))

    engine.run(scenario())
