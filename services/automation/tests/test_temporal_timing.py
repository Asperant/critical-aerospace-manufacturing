"""The workflow's timing observation: elapsed time and approval waits (WP-AUTO-007).

Times are the SDK test server's clock, skipped forward by the test. Nothing here
measures control-plane overhead or any performance threshold.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from automation import WorkflowState
from automation.temporal_activities import ProtectedActionActivities
from automation.temporal_workflow import ApprovalWaits, ProtectedActionWorkflow
from temporal_server import Engine
from temporalio import workflow
from temporalio.api.enums.v1 import EventType
from temporalio.worker import Replayer, UnsandboxedWorkflowRunner, Worker
from test_temporal_workflow import WAITING, Run, live, now
from test_workflow import NARROW

W = WorkflowState


def timings(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    return [
        record.__dict__["automation_timing"]
        for record in caplog.records
        if "automation_timing" in record.__dict__
    ]


@pytest.fixture(autouse=True)
def _capture(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="temporalio.workflow")


def assert_adds_up(timing: dict[str, Any]) -> None:
    assert timing["timing_valid"] is True
    assert timing["approval_wait_seconds"] >= 0 and timing["other_seconds"] >= 0
    assert timing["elapsed_seconds"] == pytest.approx(
        timing["approval_wait_seconds"] + timing["other_seconds"]
    )


START = datetime(2026, 1, 1, tzinfo=UTC)


def observed(*changes: tuple[str, int]) -> ApprovalWaits:
    waits = ApprovalWaits()
    for state, seconds in changes:
        waits.enter(state, START + timedelta(seconds=seconds))
    return waits


def test_each_wait_is_counted_once_and_elapsed_is_wait_plus_the_rest() -> None:
    waits = observed(
        ("RUNNING", 0),
        (WAITING, 10),
        ("RUNNING", 40),
        ("WAITING:WAITING_FOR_TIMER", 50),  # a verification delay
        ("RUNNING", 90),
        (WAITING, 100),
        (WAITING, 105),  # re-entering closes before it opens
        ("COMPLETED", 125),
    )
    assert waits.report(START) == {
        "timing_valid": True,
        "approval_wait_intervals": 3,
        "elapsed_seconds": 125.0,
        "approval_wait_seconds": 55.0,
        "other_seconds": 70.0,
    }


@pytest.mark.parametrize(
    ("changes", "started"),
    [
        # Counted as it is, this would be 60 seconds of waiting in 50 elapsed.
        (((WAITING, 10), ("RUNNING", 40), (WAITING, 20), ("COMPLETED", 50)), 0),
        (((WAITING, 10), ("COMPLETED", 5)), 0),
        ((("RUNNING", 10), ("COMPLETED", 20)), 15),  # before the start itself
    ],
    ids=["overlapping-waits", "inside-a-wait", "before-the-start"],
)
def test_a_clock_that_steps_back_gives_no_durations(
    changes: tuple[tuple[str, int], ...], started: int
) -> None:
    timing = observed(*changes).report(START + timedelta(seconds=started))
    assert set(timing) == {"timing_valid", "approval_wait_intervals"}
    assert timing["timing_valid"] is False


class Raises(logging.Filter):
    """A log filter that raises on the timing record, as broken logging would."""

    def __init__(self) -> None:
        super().__init__()
        self.hits = 0

    def filter(self, record: logging.LogRecord) -> bool:
        if "automation_timing" not in record.__dict__:
            return True
        self.hits += 1
        raise RuntimeError("broken log pipeline")


@pytest.mark.parametrize("broken", ["logger", "observer"])
def test_broken_diagnostics_change_nothing_about_the_action(
    engine: Engine,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    broken: str,
) -> None:
    failures: list[str] = []

    def enter(self: ApprovalWaits, state: str, now: datetime) -> None:
        if state == WAITING:  # part of the way through the action
            failures.append(state)
            raise RuntimeError("broken observer")

    async def scenario() -> None:
        run = Run(engine, live())
        if broken == "observer":
            # Unsandboxed, so that the workflow sees the patched class.
            monkeypatch.setattr(ApprovalWaits, "enter", enter)
            bound = ProtectedActionActivities(
                run.flow.activities(), clock=now, worker_identity=run.client.identity
            )
            worker = Worker(
                run.client,
                task_queue=run.queue,
                workflows=[ProtectedActionWorkflow],
                activities=bound.all(),
                max_cached_workflows=0,
                workflow_runner=UnsandboxedWorkflowRunner(),
            )
        else:
            worker = run.worker()
        async with asyncio.timeout(90), worker:
            await run.start()
            await run.reached(WAITING)
            await run.decide()
            result = await run.result()
        assert (result.state, result.sent, run.flow.sends) == (W.COMPLETED, True, 1)
        assert result.lifecycle == (
            "CREATED",
            "RUNNING",
            WAITING,
            "RUNNING",
            "COMPLETED",
        )
        history = await run.handle.fetch_history()
        assert all(
            event.event_type != EventType.EVENT_TYPE_WORKFLOW_TASK_FAILED
            for event in history.events
        )

    broken_log = Raises()
    if broken == "logger":
        workflow.logger.base_logger.addFilter(broken_log)
    try:
        engine.run(scenario())
    finally:
        workflow.logger.base_logger.removeFilter(broken_log)
    # The fault really happened, and no half-made record was logged.
    assert broken_log.hits or failures
    assert timings(caplog) == []


def test_two_waits_are_summed_and_a_foreign_wake_up_ends_neither(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        facts = run.flow.case.providers.facts
        genuine, facts["approval"] = facts["approval"], None
        async with run.worker():
            await run.start()
            await run.reached(WAITING)
            await engine.env.sleep(timedelta(minutes=10))
            await run.decide("req-other")
            await run.decide()  # no decision to read yet: a second wait
            await run.reached(WAITING, 2)
            assert timings(caplog) == []  # nothing until the instance ends
            await engine.env.sleep(timedelta(minutes=5))
            facts["approval"] = genuine
            await run.decide()
            result = await run.result()  # also replays the history
        assert result.state is W.COMPLETED and result.ignored_signals == 1
        [timing] = timings(caplog)
        assert timing["end_state"] == "COMPLETED"
        assert timing["approval_wait_intervals"] == 2
        assert 900 <= timing["approval_wait_seconds"] < 960
        assert_adds_up(timing)

    engine.run(scenario())


def test_a_wait_spans_a_replaced_worker_and_replay_logs_nothing_more(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    async def scenario() -> None:
        run = Run(engine, live())
        async with run.worker():
            await run.start()
            await run.reached(WAITING)
        await engine.env.sleep(timedelta(minutes=10))  # no worker at all
        async with run.worker():
            await run.decide()
            result = await run.result()
            await run.handle.query(ProtectedActionWorkflow.lifecycle)
        history = await run.handle.fetch_history()
        await Replayer(workflows=[ProtectedActionWorkflow]).replay_workflow(history)
        assert result.state is W.COMPLETED
        [timing] = timings(caplog)
        assert timing["approval_wait_intervals"] == 1
        assert 600 <= timing["approval_wait_seconds"] < 660  # worker outage included
        assert_adds_up(timing)

    engine.run(scenario())


@pytest.mark.parametrize(
    ("variant", "state", "intervals", "waited"),
    [(None, W.CANCELLED, 1, 1800), (NARROW, W.COMPLETED, 0, 0)],
    ids=["approval-expired", "no-approval-needed"],
)
def test_an_expired_wait_and_an_action_that_never_waits(
    engine: Engine,
    caplog: pytest.LogCaptureFixture,
    variant: str | None,
    state: W,
    intervals: int,
    waited: int,
) -> None:
    async def scenario() -> None:
        run = Run(engine, live(variant))
        async with run.worker():
            await run.start()
            result = await run.result()
        assert result.state is state
        [timing] = timings(caplog)
        assert timing["end_state"] == state.value
        assert timing["approval_wait_intervals"] == intervals
        assert waited <= timing["approval_wait_seconds"] <= waited + 60
        assert_adds_up(timing)

    engine.run(scenario())
