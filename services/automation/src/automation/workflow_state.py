"""IC-AUTO-001 ``automation.workflow-state.v1``: one protected action's workflow state.

A read of one engine run. The run answers the ``cap.automation.state.v1`` query about
itself, ``describe`` gives the engine's status and, only once the run completed, its
typed ``WorkflowResult`` gives the end. The record grants nothing and infers nothing:

- ``CURRENT``: the engine said RUNNING both before and after the workflow answered.
  It is a sample taken then, not a freshness or authority guarantee.
- ``TERMINAL``: the run completed; state, end reason and outcome are its result's.
- ``LAST_OBSERVED``: the run closed without a readable result. The state is the last
  the workflow reached, not what holds now, and there is no outcome.
- ``UNAVAILABLE``: there is no state to report, because the run never entered the
  action sequence or could not be asked.

The workflow holds no branch identity, so ``branch_id`` is always null and a consumer
that needs branch isolation cannot take it from here. Engine status is kept apart
from domain state: a COMPLETED run may have ended CANCELLED or FAILED, and only the
outcome says whether an effect was verified. ``observed_at`` is when the reader
assembled the record. Anything the engine returns that does not fit the run, the
action or itself is refused, never repaired. A schema cannot say that ``state`` is the
last lifecycle entry, or that the nested outcome names this world and action; the
record enforces both and a consumer of raw payloads must check them. This is a
library read over an engine
client the caller already holds; there is no transport and no caller authorization.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from temporalio.client import (
    Client,
    WorkflowExecutionDescription,
    WorkflowFailureError,
    WorkflowHandle,
    WorkflowQueryFailedError,
    WorkflowQueryRejectedError,
)
from temporalio.service import RPCError, RPCStatusCode

from automation.model import ident, utc
from automation.outcome import AutomationOutcome
from automation.temporal_workflow import (
    STATE_QUERY,
    STATE_TAIL,
    WORKFLOW_NAME,
    StateSnapshot,
    workflow_id_for_identity,
)
from automation.workflow import (
    DEFINITION_ID,
    DEFINITION_VERSION,
    STATE_FOR,
    WorkflowEndReason,
    WorkflowResult,
    WorkflowState,
)

WORKFLOW_STATE_CONTRACT = "automation.workflow-state.v1"
#: The canonical sets (02 Automation Architecture); this definition emits a subset.
STATES = (
    "CREATED",
    "RUNNING",
    "WAITING",
    "COMPLETED",
    "FAILED",
    "SUSPENDED",
    "CANCELLED",
    "COMPENSATING",
    "MANUAL_INTERVENTION_REQUIRED",
)
WAIT_REASONS = (
    "WAITING_FOR_APPROVAL",
    "WAITING_FOR_SCHEDULER",
    "WAITING_FOR_EVENT",
    "WAITING_FOR_TIMER",
    "WAITING_FOR_DEPENDENCY",
)
_RUNNING, _COMPLETED = "RUNNING", "COMPLETED"
#: Each reason for having no outcome, with the one state the workflow ends in for it.
_UNSENT = frozenset(
    (reason.value, state.value)
    for reason, state in (
        (WorkflowEndReason.CANCEL_REQUESTED, WorkflowState.CANCELLED),
        (WorkflowEndReason.APPROVAL_WAIT_EXPIRED, WorkflowState.CANCELLED),
        (WorkflowEndReason.APPROVAL_NOT_SATISFIED, WorkflowState.CANCELLED),
        (WorkflowEndReason.NOT_ALLOWED_TO_SEND, WorkflowState.FAILED),
    )
)
#: Failures of a single read that leave the rest of the record usable.
_UNREADABLE = (RPCError, KeyError, RuntimeError, TypeError, ValueError)


class Observation(StrEnum):
    CURRENT = "CURRENT"
    TERMINAL = "TERMINAL"
    LAST_OBSERVED = "LAST_OBSERVED"
    UNAVAILABLE = "UNAVAILABLE"


class WorkflowStateError(ValueError):
    """What the engine returned does not belong to the run or action asked for."""


def _step(entry: str) -> tuple[str, str | None]:
    """``STATE`` or ``WAITING:REASON``, checked against the canonical sets."""
    state, _, reason = entry.partition(":")
    if state not in STATES or (reason or None) not in (None, *WAIT_REASONS):
        raise WorkflowStateError("unknown lifecycle state")
    if (state == "WAITING") != bool(reason):
        raise WorkflowStateError("a wait reason belongs to WAITING only")
    return state, reason or None


def _end_agrees(
    state: str, end_reason: str | None, outcome: AutomationOutcome | None
) -> bool:
    """Exactly one of an outcome or a reason for having none, and the state follows."""
    if outcome is None:
        return (end_reason, state) in _UNSENT
    expected = STATE_FOR.get(outcome.state)
    return end_reason is None and expected is not None and expected.value == state


@dataclass(frozen=True)
class WorkflowStateRecord:
    observation: Observation
    #: The engine's execution status, never a business result.
    engine_status: str
    #: The reader's clock when it assembled the record.
    observed_at: datetime
    workflow_id: str
    run_id: str
    definition_id: str | None = None
    definition_version: int | None = None
    environment_id: str | None = None
    world_id: str | None = None
    action_id: str | None = None
    correlation_id: str | None = None
    simulation_run_id: str | None = None
    lifecycle: tuple[str, ...] = ()
    lifecycle_truncated: bool = False
    end_reason: str | None = None
    outcome: AutomationOutcome | None = None
    branch_id: str | None = None

    def __post_init__(self) -> None:
        if not utc(self.observed_at):
            raise WorkflowStateError("observed_at: aware UTC instant required")
        steps = [_step(entry) for entry in self.lifecycle]
        identity = (self.environment_id, self.world_id, self.action_id)
        if None in identity and any(
            value is not None
            for value in (
                *identity,
                self.correlation_id,
                self.simulation_run_id,
                self.branch_id,
            )
        ):
            raise WorkflowStateError("the admitted identity is whole or absent")
        definition = (self.definition_id, self.definition_version)
        if definition not in ((None, None), (DEFINITION_ID, DEFINITION_VERSION)):
            raise WorkflowStateError("unsupported definition")
        allowed = {
            Observation.CURRENT: self.engine_status == _RUNNING,
            Observation.TERMINAL: self.engine_status == _COMPLETED,
            Observation.LAST_OBSERVED: self.engine_status != _RUNNING,
            Observation.UNAVAILABLE: True,
        }
        if not allowed[self.observation]:
            raise WorkflowStateError("observation does not fit the engine status")
        if (self.observation is Observation.UNAVAILABLE) == bool(self.lifecycle):
            raise WorkflowStateError("a state is reported exactly when one was read")
        sampled = (Observation.CURRENT, Observation.LAST_OBSERVED)
        if self.observation in sampled and self.action_id is None:
            raise WorkflowStateError("a sampled state needs the admitted identity")
        terminal = self.observation is Observation.TERMINAL
        ended = self.end_reason is not None or self.outcome is not None
        if ended and not terminal:
            raise WorkflowStateError("an end comes only from the actual result")
        if terminal and not _end_agrees(steps[-1][0], self.end_reason, self.outcome):
            raise WorkflowStateError("the end does not fit the state")
        if self.outcome is not None and self.action_id is not None:
            named = (self.outcome.world_id, self.outcome.action_id)
            if named != (self.world_id, self.action_id):
                raise WorkflowStateError("the outcome belongs to another action")
        if len(self.lifecycle) > STATE_TAIL:
            raise WorkflowStateError("lifecycle tail is too long")

    def record(self) -> dict[str, Any]:
        """The ``automation.workflow-state.v1`` payload: identifiers, states, codes."""
        steps = [_step(entry) for entry in self.lifecycle]
        state, wait_reason = steps[-1] if steps else (None, None)
        return {
            "contract_version": WORKFLOW_STATE_CONTRACT,
            "observation": self.observation.value,
            "engine_status": self.engine_status,
            "observed_at": self.observed_at.isoformat(),
            "workflow_id": self.workflow_id,
            "run_id": self.run_id,
            "definition_id": self.definition_id,
            "definition_version": self.definition_version,
            "environment_id": self.environment_id,
            "world_id": self.world_id,
            "action_id": self.action_id,
            "correlation_id": self.correlation_id,
            "simulation_run_id": self.simulation_run_id,
            "branch_id": self.branch_id,
            "state": state,
            "wait_reason": wait_reason,
            "lifecycle": [{"state": s, "wait_reason": r} for s, r in steps],
            "lifecycle_truncated": self.lifecycle_truncated,
            "end_reason": self.end_reason,
            "outcome": None if self.outcome is None else self.outcome.record(),
        }


def _status(
    description: WorkflowExecutionDescription, workflow_id: str, run_id: str
) -> str:
    described = (description.id, description.run_id, description.workflow_type)
    if described != (workflow_id, run_id, WORKFLOW_NAME):
        raise WorkflowStateError("the engine described another run or workflow")
    if description.status is None:
        raise WorkflowStateError("the engine reported no status")
    return description.status.name


async def _ask(
    handle: WorkflowHandle[Any, Any],
    run_id: str,
    identity: tuple[str, str, str],
    timeout: timedelta,
) -> StateSnapshot | None:
    """The run's own view, or None when it cannot be asked: no worker in time, a
    worker without the query, or an answer that cannot be decoded."""
    try:
        snapshot = await handle.query(
            STATE_QUERY, result_type=StateSnapshot, rpc_timeout=timeout
        )
    except (WorkflowQueryFailedError, WorkflowQueryRejectedError, *_UNREADABLE):
        return None
    if (snapshot.definition_id, snapshot.definition_version) != (
        DEFINITION_ID,
        DEFINITION_VERSION,
    ):
        raise WorkflowStateError("the answer is from another definition")
    named = (snapshot.environment_id, snapshot.world_id, snapshot.action_id)
    if snapshot.run_id != run_id or named not in (identity, (None, None, None)):
        raise WorkflowStateError("the answer names another run or action")
    carried = (snapshot.correlation_id, snapshot.simulation_run_id, snapshot.branch_id)
    if named == (None, None, None) and (snapshot.lifecycle or any(carried)):
        raise WorkflowStateError("state without an admitted identity")
    return snapshot


async def _result(
    handle: WorkflowHandle[Any, WorkflowResult],
    workflow_id: str,
    identity: tuple[str, str, str],
    timeout: timedelta,
) -> WorkflowResult | None:
    try:
        result = await handle.result(follow_runs=False, rpc_timeout=timeout)
    except (WorkflowFailureError, *_UNREADABLE):
        return None
    outcome = result.outcome
    if result.workflow_id != workflow_id or (
        outcome is not None
        and (outcome.world_id, outcome.action_id) != (identity[1], identity[2])
    ):
        raise WorkflowStateError("the result belongs to another action")
    if (result.definition_id, result.definition_version) != (
        DEFINITION_ID,
        DEFINITION_VERSION,
    ):
        raise WorkflowStateError("the result is from another definition")
    reason = None if result.end_reason is None else result.end_reason.value
    agrees = _end_agrees(result.state.value, reason, outcome)
    if not agrees or result.lifecycle[-1:] != (result.state.value,):
        raise WorkflowStateError("the result contradicts itself")
    return result


async def read_workflow_state(
    client: Client,
    *,
    environment_id: str,
    world_id: str,
    action_id: str,
    clock: Callable[[], datetime],
    timeout: timedelta,
) -> WorkflowStateRecord | None:
    """The state of this action's latest run, pinned to that run for every read.

    ``None`` means the engine holds no run for it now; retention removes closed runs,
    so that is not proof none ever ran. ``timeout`` bounds each engine call, not the
    whole read. Engine errors other than "not found" from ``describe`` are raised.
    """
    identity = (environment_id, world_id, action_id)
    if not all(ident(value) for value in identity):
        raise ValueError("environment, world and action identifiers are required")
    if timeout <= timedelta(0):
        raise ValueError("a positive timeout is required")
    workflow_id = workflow_id_for_identity(*identity)
    try:
        latest = await client.get_workflow_handle(workflow_id).describe(
            rpc_timeout=timeout
        )
    except RPCError as error:
        if error.status is RPCStatusCode.NOT_FOUND:
            return None
        raise
    run_id = latest.run_id
    if not ident(run_id):
        raise WorkflowStateError("the engine named no run")
    status = _status(latest, workflow_id, run_id)
    handle = client.get_workflow_handle(
        workflow_id, run_id=run_id, result_type=WorkflowResult
    )
    snapshot = await _ask(handle, run_id, identity, timeout)
    if status == _RUNNING:
        again = await handle.describe(rpc_timeout=timeout)
        status = _status(again, workflow_id, run_id)
        if status != _RUNNING:
            # It closed while being asked; ask the closed run again.
            snapshot = await _ask(handle, run_id, identity, timeout)
    result = None
    if status == _COMPLETED:
        result = await _result(handle, workflow_id, identity, timeout)

    tail: tuple[str, ...] = ()
    truncated = False
    if result is not None:
        observation = Observation.TERMINAL
        tail = result.lifecycle[-STATE_TAIL:]
        truncated = len(result.lifecycle) > STATE_TAIL
        if snapshot is not None and tuple(snapshot.lifecycle) != tail:
            raise WorkflowStateError("the run's answer contradicts its result")
    elif snapshot is not None and snapshot.lifecycle:
        running = status == _RUNNING
        observation = Observation.CURRENT if running else Observation.LAST_OBSERVED
        tail = tuple(snapshot.lifecycle)
        truncated = snapshot.lifecycle_truncated
    else:
        observation = Observation.UNAVAILABLE

    definition = result or snapshot
    return WorkflowStateRecord(
        observation=observation,
        engine_status=status,
        observed_at=clock(),
        workflow_id=workflow_id,
        run_id=run_id,
        definition_id=None if definition is None else definition.definition_id,
        definition_version=(
            None if definition is None else definition.definition_version
        ),
        environment_id=None if snapshot is None else snapshot.environment_id,
        world_id=None if snapshot is None else snapshot.world_id,
        action_id=None if snapshot is None else snapshot.action_id,
        correlation_id=None if snapshot is None else snapshot.correlation_id,
        simulation_run_id=None if snapshot is None else snapshot.simulation_run_id,
        branch_id=None if snapshot is None else snapshot.branch_id,
        lifecycle=tail,
        lifecycle_truncated=truncated,
        end_reason=(
            None
            if result is None or result.end_reason is None
            else result.end_reason.value
        ),
        outcome=None if result is None else result.outcome,
    )


__all__ = [
    "STATES",
    "WAIT_REASONS",
    "WORKFLOW_STATE_CONTRACT",
    "Observation",
    "WorkflowStateError",
    "WorkflowStateRecord",
    "read_workflow_state",
]
