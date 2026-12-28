"""Which clock judges an approval at the submit boundary.

The activity runs in the SDK's activity test environment with a test UTC clock.
Nothing here attests a live clock.
"""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import UTC, datetime, timedelta

import pytest
from automation.temporal_activities import ProtectedActionActivities
from automation.temporal_workflow import SubmitInput
from automation.workflow import SubmitReport
from automation.workflow_context import WorkflowContext
from temporalio.testing import ActivityEnvironment
from test_workflow import Flow

HOUR = timedelta(hours=1)
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def submit(
    *,
    approved: datetime,
    expires: datetime,
    clock: datetime,
    server: datetime,
    workflow: datetime,
    simulation_seconds: float | None = None,
) -> tuple[SubmitReport, Flow]:
    flow = Flow()
    flow.case.change("approval", approved_at=approved, expires_at=expires)
    command = flow.case.command
    context = WorkflowContext(
        flow.case.binding.world_id,
        command["correlation_id"],
        None,
        "trace-1",
        utc_time=None if simulation_seconds is not None else workflow,
        simulation_seconds=simulation_seconds,
        simulation_run_id=None if simulation_seconds is None else "run-1",
    )
    bound = ProtectedActionActivities(
        flow.activities(), clock=lambda: clock, worker_identity="clock-test-worker"
    )
    environment = ActivityEnvironment()
    environment.info = dataclasses.replace(
        environment.info,
        started_time=server,
        workflow_id="wf-1",
        workflow_run_id="run-1",
    )
    request = SubmitInput(context, flow.case.binding, command, True, workflow)
    report = asyncio.run(environment.run(bound.submit, request))
    return report, flow


def reasons(report: SubmitReport) -> list[str]:
    return [reason.value for reason in report.submission.decision.reasons]


def test_an_ahead_server_or_workflow_clock_cannot_start_an_approval_early() -> None:
    report, flow = submit(
        approved=NOW + timedelta(minutes=5),
        expires=NOW + 3 * HOUR,
        clock=NOW,
        server=NOW + HOUR,
        workflow=NOW + HOUR,
    )
    assert reasons(report) == ["APPROVAL_NOT_YET_VALID"] and flow.sends == 0


@pytest.mark.parametrize(
    "old", [timedelta(0), 2 * HOUR], ids=["delayed-execution", "behind-timestamps"]
)
def test_an_old_timestamp_cannot_extend_an_expired_approval(old: timedelta) -> None:
    then = NOW - 2 * HOUR
    report, flow = submit(
        approved=NOW - 3 * HOUR,
        expires=NOW - timedelta(minutes=1),
        clock=NOW,
        server=NOW - old,
        workflow=then,
    )
    assert reasons(report) == ["APPROVAL_EXPIRED"] and flow.sends == 0


def test_the_injected_clock_alone_admits_a_valid_approval() -> None:
    report, flow = submit(
        approved=NOW - HOUR,
        expires=NOW + HOUR,
        clock=NOW,
        server=NOW + 10 * HOUR,  # ignored, even though it is past the expiry
        workflow=NOW - 10 * HOUR,
    )
    assert report.submission.sent and flow.sends == 1


@pytest.mark.parametrize("seconds", [0.0, 10**12])
def test_simulation_time_never_sets_an_approval_lifetime(seconds: float) -> None:
    report, flow = submit(
        approved=NOW - HOUR,
        expires=NOW + HOUR,
        clock=NOW,
        server=NOW,
        workflow=NOW,
        simulation_seconds=seconds,
    )
    assert report.submission.sent and flow.sends == 1


def test_a_clock_that_is_not_utc_sends_nothing() -> None:
    report, flow = submit(
        approved=NOW - HOUR,
        expires=NOW + HOUR,
        clock=NOW.replace(tzinfo=None),
        server=NOW,
        workflow=NOW,
    )
    assert reasons(report) == ["CLOCK_INVALID"] and flow.sends == 0
