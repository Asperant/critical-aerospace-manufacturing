"""Restores the workflow context inside an activity (CHG-035 BIND-EVT002-TEMPORAL).

The restored value keeps the engine's exact workflow, run and activity identity
beside the carried world, causal, trace and time values, for code that runs within
the activity. It is metadata: it authenticates nothing and authorizes nothing.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime

from cap_contracts.envelope import SimulationTime
from temporalio import activity

from automation.model import ActionBinding
from automation.workflow_context import ContextError, WorkflowContext


@dataclass(frozen=True)
class ActivityContext:
    world_id: str
    environment_id: str
    action_id: str
    correlation_id: str
    causation_id: str | None
    trace_id: str
    time: datetime | SimulationTime
    workflow_id: str
    run_id: str
    activity_id: str
    activity_type: str
    task_queue: str
    worker_identity: str
    branch_id: str | None = None


_CURRENT: ContextVar[ActivityContext | None] = ContextVar(
    "automation_activity_context", default=None
)


def current() -> ActivityContext | None:
    """The context of the activity now running, if any."""
    return _CURRENT.get()


@contextmanager
def restored(
    context: WorkflowContext, binding: ActionBinding, *, worker_identity: str
) -> Iterator[ActivityContext]:
    info = activity.info()
    if context.world_id != binding.world_id:
        raise ContextError("world does not match the action")
    if info.workflow_id is None or info.workflow_run_id is None:
        raise ContextError("activity is not bound to a workflow run")
    if not isinstance(worker_identity, str) or not worker_identity:
        raise ContextError("worker identity is required")
    time: datetime | SimulationTime
    if context.utc_time is not None:
        time = context.utc_time
    else:
        time = SimulationTime(
            context.simulation_seconds or 0, context.simulation_run_id or ""
        )
    value = ActivityContext(
        context.world_id,
        binding.environment_id,
        binding.action_id,
        context.correlation_id,
        context.causation_id,
        context.trace_id,
        time,
        info.workflow_id,
        info.workflow_run_id,
        info.activity_id,
        info.activity_type,
        info.task_queue,
        worker_identity,
        context.branch_id,
    )
    token = _CURRENT.set(value)
    try:
        yield value
    finally:
        _CURRENT.reset(token)


__all__ = ["ActivityContext", "current", "restored"]
