"""What the workflow does with a start input it cannot decode (WP-AUTO-001).

SDK test server and doubles. Single-argument starts only: a start with two or more
arguments is still decoded by the SDK and stalls.
"""

from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
from automation.temporal_workflow import (
    WORKFLOW_NAME,
    ProtectedActionWorkflow,
    workflow_id_for,
)
from temporal_server import Engine
from temporalio import workflow
from temporalio.api.common.v1 import Payload
from temporalio.api.enums.v1 import EventType
from temporalio.client import (
    WorkflowExecutionStatus,
    WorkflowFailureError,
    WorkflowHistory,
)
from temporalio.common import RawValue
from temporalio.exceptions import ApplicationError
from temporalio.worker import Replayer, UnsandboxedWorkflowRunner
from test_temporal_workflow import Run, live, request_for
from test_workflow import NARROW

MARKER = "not-for-the-failure"
FIXTURE = (
    Path(__file__).with_name("fixtures") / "protected_action_history_c09c78fc.json"
)
DROP = object()


def changed(*path: str, value: object) -> Any:
    def apply(raw: dict[str, Any]) -> list[Any]:
        target = raw
        for key in path[:-1]:
            target = target[key]
        if value is DROP:
            del target[path[-1]]
        else:
            target[path[-1]] = value
        return [raw]

    return apply


def payload(data: bytes, encoding: bytes = b"json/plain") -> Any:
    raw = RawValue(Payload(metadata={"encoding": encoding}, data=data))
    return lambda _raw: [raw]


def only(argument: object) -> Any:
    return lambda _raw: [argument]


def simulated(seconds: object) -> Any:
    def apply(raw: dict[str, Any]) -> list[Any]:
        raw["context"] |= {
            "utc_time": None,
            "simulation_seconds": seconds,
            "simulation_run_id": "run-1",
        }
        return [raw]

    return apply


MALFORMED = {
    "duration-negative": changed("activity_timeout_seconds", value=-1.0),
    "duration-overflow": changed("submit_timeout_seconds", value=1e300),
    "duration-text": changed("approval_timeout_seconds", value=MARKER),
    "approval-boolean": changed("approval_timeout_seconds", value=True),
    "activity-boolean": changed("activity_timeout_seconds", value=True),
    "submit-boolean": changed("submit_timeout_seconds", value=False),
    "simulation-boolean": simulated(True),
    "field-missing": changed("submit_timeout_seconds", value=DROP),
    "context-blank-world": changed("context", "world_id", value=" "),
    "context-missing": changed("context", value=DROP),
    "context-null": changed("context", value=None),
    "context-bad-time": changed("context", "utc_time", value=MARKER),
    "context-naive-time": changed("context", "utc_time", value="2026-12-19T00:00:00"),
    "binding-null": changed("binding", value=None),
    "binding-number": changed("binding", "action_id", value=5),
    "command-list": changed("command", value=[]),
    "policy-no-attempts": changed("verification", "max_attempts", value=0),
    "policy-attempts-boolean": changed(
        "verification", value={"max_attempts": True, "delays_seconds": []}
    ),
    "policy-attempts-fraction": changed(
        "verification", value={"max_attempts": 1.5, "delays_seconds": []}
    ),
    "policy-attempts-float": changed(
        "verification", value={"max_attempts": 2.0, "delays_seconds": [1.0]}
    ),
    "policy-delay-boolean": changed(
        "verification", value={"max_attempts": 2, "delays_seconds": [True]}
    ),
    "input-text": only(MARKER),
    "input-null": only(None),
    "input-list": only([MARKER]),
    "bad-json": payload(b"{" + MARKER.encode()),
    "unknown-encoding": payload(MARKER.encode(), MARKER.encode()),
    "no-argument": lambda _raw: [],
}


async def start_raw(run: Run, arguments: list[Any]) -> Any:
    return await run.client.start_workflow(
        WORKFLOW_NAME,
        args=arguments,
        id=workflow_id_for(run.flow.case.binding),
        task_queue=run.queue,
    )


@pytest.mark.parametrize("case", MALFORMED)
def test_an_input_that_cannot_be_decoded_fails_before_any_activity(
    engine: Engine, case: str
) -> None:
    async def scenario() -> None:
        run = Run(engine, live(NARROW))
        arguments = MALFORMED[case](copy.deepcopy(asdict(request_for(run.flow))))
        async with run.worker():
            handle = await start_raw(run, arguments)
            with pytest.raises(WorkflowFailureError) as failure:
                await asyncio.wait_for(handle.result(), 20)
            described = await handle.describe()
            events = (await handle.fetch_history()).events
        cause = failure.value.cause
        assert isinstance(cause, ApplicationError) and cause.non_retryable
        assert (cause.type, cause.message) == (
            "MalformedInput",
            "workflow input cannot be admitted",
        )
        assert cause.cause is None
        assert described.status is WorkflowExecutionStatus.FAILED
        kinds = {e.event_type for e in events}
        assert EventType.EVENT_TYPE_WORKFLOW_TASK_FAILED not in kinds
        assert EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED not in kinds
        closed = events[-1].workflow_execution_failed_event_attributes
        assert MARKER not in str(closed)
        assert not run.flow.asked and run.flow.sends == 0

    engine.run(scenario())


def utc(raw: dict[str, Any]) -> list[Any]:
    raw["activity_timeout_seconds"] = 30  # a whole number stays valid
    return [raw]


@pytest.mark.parametrize(
    "change",
    [
        utc,
        simulated(12.5),
        simulated(0),
        changed("unknown", value=1),
        changed("verification", value={"max_attempts": 2, "delays_seconds": [1]}),
    ],
    ids=["utc", "simulation", "simulation-zero", "unknown-field", "whole-delay"],
)
def test_a_valid_input_still_sends_once(engine: Engine, change: Any) -> None:
    async def scenario() -> None:
        run = Run(engine, live(NARROW))
        arguments = change(copy.deepcopy(asdict(request_for(run.flow))))
        async with run.worker():
            handle = await start_raw(run, arguments)
            result = await asyncio.wait_for(handle.result(), 20)
        assert result["state"] == "COMPLETED" and run.flow.sends == 1

    engine.run(scenario())


def recorded(*, open_at_approval: bool) -> WorkflowHistory:
    saved = json.loads(FIXTURE.read_text())
    events = saved["history"]["events"]
    if open_at_approval:
        timer = next(
            i for i, e in enumerate(events) if "timerStartedEventAttributes" in e
        )
        events = events[: timer + 1]
    return WorkflowHistory.from_json(saved["workflow_id"], {"events": events})


@workflow.defn(name=WORKFLOW_NAME)
class Incompatible:
    """Stands for a later release that cannot decode an input already running."""

    @workflow.run
    async def run(self, _payload: RawValue) -> None:
        raise ApplicationError("no", type="MalformedInput", non_retryable=True)


@pytest.mark.parametrize("open_at_approval", [False, True], ids=["completed", "open"])
def test_a_history_recorded_before_this_change_replays(open_at_approval: bool) -> None:
    async def scenario() -> None:
        history = recorded(open_at_approval=open_at_approval)
        await Replayer(workflows=[ProtectedActionWorkflow]).replay_workflow(history)
        # The replay does notice incompatible code, and does not accept its failure.
        refusing = Replayer(
            workflows=[Incompatible], workflow_runner=UnsandboxedWorkflowRunner()
        )
        with pytest.raises(workflow.NondeterminismError):
            await refusing.replay_workflow(history)

    asyncio.run(scenario())
