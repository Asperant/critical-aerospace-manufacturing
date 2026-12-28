"""Fifty protected actions waiting at once on one worker (WP-AUTO-007).

Component evidence for the state-integrity part of NFR-CAP-008: the SDK's test
server, fixture activities with one independent double per action, and a worker
replaced while every instance waits. It is not a capacity measurement, not the
shared server and not acceptance.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any

import pytest
from automation import (
    ActionBinding,
    EffectRequest,
    GuardActivities,
    OutcomeState,
    PolicyFact,
    Reason,
    WorkflowEndReason,
    WorkflowState,
)
from automation.activity_context import ActivityContext, current
from automation.outcome import Attempt
from automation.temporal_workflow import ProtectedActionWorkflow, workflow_id_for
from automation.worker import build_worker, start_protected_action
from automation.workflow import SubmitReport
from automation.workflow_context import WorkflowContext
from doubles import binding_for, build
from temporal_server import Engine
from temporalio.client import WorkflowExecutionStatus
from temporalio.worker import Replayer
from test_outcome import Script, found, twin_for
from test_temporal_workflow import WAITING, now, request_for
from test_workflow import Flow

APPROVED, UNDECIDED, CANCELED, BORROWED = "approved", "undecided", "cancel", "other"
GROUPS = {APPROVED: 35, UNDECIDED: 5, CANCELED: 5, BORROWED: 5}
RAN = ("CREATED", "RUNNING", WAITING)
W, E = WorkflowState, WorkflowEndReason


@dataclass
class Instance:
    group: str
    action: str
    flow: Flow
    approval: Any  # the fixture approval; no provider has it until all wait


def instance(group: str, number: int) -> Instance:
    """One action with its own command identities, facts and effect."""
    action = f"act-{number:02d}-{uuid.uuid4().hex[:8]}"
    flow = Flow()
    flow.case = build(
        "place-hold",
        command_id=str(uuid.uuid4()),
        idempotency_key=f"key-{action}",
        correlation_id=f"corr-{action}",
        material_hold_id=f"HOLD-{number:03d}",
    )
    flow.case.binding = binding_for(flow.case.command, action_id=action)
    flow.case.change(
        "approval",
        approved_at=now() - timedelta(minutes=10),
        expires_at=now() + timedelta(minutes=50),
        action_ids=(action,),
    )
    flow.effect = EffectRequest.from_command(flow.case.binding, flow.case.command)
    flow.core, flow.twin = Script(found(flow.effect)), Script(twin_for(flow.effect))
    flow.ref = f"req-{action}"
    facts = flow.case.providers.facts
    approval, facts["approval"] = facts["approval"], None
    return Instance(group, action, flow, approval)


class Fleet:
    """The one worker's activities, routed to the double of the action named."""

    def __init__(self, instances: list[Instance]) -> None:
        self._inner: dict[str, GuardActivities] = {
            i.action: i.flow.activities() for i in instances
        }
        self.calls: list[tuple[str, str, ActivityContext | None]] = []

    def _for(self, activity: str, action: str) -> GuardActivities:
        self.calls.append((activity, action, current()))
        return self._inner[action]

    async def validate(
        self, binding: ActionBinding, command: Mapping[str, Any]
    ) -> PolicyFact | None:
        return await self._for("validate", binding.action_id).validate(binding, command)

    async def request_approval(self, binding: ActionBinding) -> str:
        inner = self._for("request_approval", binding.action_id)
        return await inner.request_approval(binding)

    async def submit(
        self,
        binding: ActionBinding,
        command: Mapping[str, Any],
        *,
        approval_required: bool,
        now: Any,
    ) -> SubmitReport:
        inner = self._for("submit", binding.action_id)
        return await inner.submit(
            binding, command, approval_required=approval_required, now=now
        )

    async def verify(self, request: EffectRequest) -> Attempt:
        return await self._for("verify", request.action_id).verify(request)


def test_fifty_waiting_actions_keep_their_own_state_across_a_new_worker(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="temporalio.workflow")
    groups = [group for group, size in GROUPS.items() for _ in range(size)]
    instances = [instance(group, number) for number, group in enumerate(groups)]
    assert len(instances) == 50
    neighbour = {
        one.action: instances[(n + 1) % len(instances)]
        for n, one in enumerate(instances)
    }
    for one in instances:  # an approval that names a different action
        if one.group == BORROWED:
            other = neighbour[one.action].action
            one.approval = replace(one.approval, action_ids=(other,))
    fleet = Fleet(instances)
    queue = f"q-{uuid.uuid4()}"
    client = engine.env.client

    def worker() -> Any:
        return build_worker(client, task_queue=queue, activities=fleet, clock=now)

    async def begin(one: Instance) -> Any:
        context = WorkflowContext(
            one.flow.case.binding.world_id,
            one.flow.case.command["correlation_id"],
            f"cause-{one.action}",
            f"trace-{one.action}",
            utc_time=now(),
        )
        request = request_for(
            one.flow,
            context=context,
            activity_timeout_seconds=120.0,
            submit_timeout_seconds=120.0,
        )
        return await start_protected_action(client, request, task_queue=queue)

    async def until_waiting(handle: Any) -> None:
        async with asyncio.timeout(180):
            while True:
                seen = await handle.query(ProtectedActionWorkflow.lifecycle)
                if seen and seen[-1] == WAITING:
                    return
                await asyncio.sleep(0.2)

    async def wake(handle: Any, ref: str) -> None:
        await handle.signal(ProtectedActionWorkflow.decision_recorded, ref)

    async def scenario() -> None:
        async with worker():
            handles = dict(
                zip(
                    [one.action for one in instances],
                    await asyncio.gather(*(begin(one) for one in instances)),
                    strict=True,
                )
            )
            await asyncio.gather(*(until_waiting(h) for h in handles.values()))
            # All fifty are open and waiting before anybody decides anything.
            described = await asyncio.gather(*(h.describe() for h in handles.values()))
            assert {d.status for d in described} == {WorkflowExecutionStatus.RUNNING}
            assert Counter(activity for activity, _, _ in fleet.calls) == {
                "validate": 50,
                "request_approval": 50,
            }
            for one in instances:  # pending: there is no decision to read
                providers = one.flow.case.providers
                assert providers.facts["approval"] is None
                assert providers.calls["approval"] == 0 and one.flow.sends == 0

        # No worker. Only now do decisions exist, for two groups; the wake-ups and
        # cancels queue in each instance's history.
        for one in instances:
            if one.group in (APPROVED, BORROWED):
                one.flow.case.providers.facts["approval"] = one.approval
            handle = handles[one.action]
            if one.group == CANCELED:
                await handle.cancel()
                continue
            await wake(handle, neighbour[one.action].flow.ref)  # somebody else's
            if one.group in (APPROVED, BORROWED):
                await wake(handle, one.flow.ref)
            if one.group == APPROVED:
                await wake(handle, one.flow.ref)  # a duplicate

        async with worker():
            decided = [one for one in instances if one.group != UNDECIDED]
            with engine.env.auto_time_skipping_disabled():
                ended = await asyncio.gather(
                    *(handles[one.action].result() for one in decided)
                )
            results = {one.action: r for one, r in zip(decided, ended, strict=True)}
            for one in instances:  # these reach their approval deadline
                if one.group == UNDECIDED:
                    results[one.action] = await handles[one.action].result()

        for one in instances:
            history = await handles[one.action].fetch_history()
            await Replayer(workflows=[ProtectedActionWorkflow]).replay_workflow(history)
        check(results)

    def check(results: dict[str, Any]) -> None:
        expected = {
            APPROVED: (W.COMPLETED, None, (*RAN, "RUNNING", "COMPLETED"), 2),
            UNDECIDED: (
                W.CANCELLED,
                E.APPROVAL_WAIT_EXPIRED,
                (*RAN, "CANCELLED"),
                1,
            ),
            CANCELED: (W.CANCELLED, E.CANCEL_REQUESTED, (*RAN, "CANCELLED"), 0),
            BORROWED: (
                W.CANCELLED,
                E.APPROVAL_NOT_SATISFIED,
                (*RAN, "RUNNING", "CANCELLED"),
                1,
            ),
        }
        called = Counter((activity, action) for activity, action, _ in fleet.calls)
        for one in instances:
            result = results[one.action]
            identity = workflow_id_for(one.flow.case.binding)
            assert result.workflow_id == identity
            assert (
                result.state,
                result.end_reason,
                result.lifecycle,
                result.ignored_signals,
            ) == expected[one.group], one.group
            sent = [c["command_id"] for c in one.flow.case.submitter.sent]
            done = one.group == APPROVED
            installed = one.flow.case.providers.facts["approval"]
            decided = one.group in (APPROVED, BORROWED)
            assert installed is (one.approval if decided else None)
            assert sent == ([one.flow.case.command["command_id"]] if done else [])
            assert result.cancel_requested is (one.group == CANCELED)
            assert [
                called[(activity, one.action)]
                for activity in ("validate", "request_approval", "submit", "verify")
            ] == [1, 1, int(one.group in (APPROVED, BORROWED)), int(done)], one.group
            if done:
                assert result.outcome.state is OutcomeState.VERIFIED_SUCCESS
                assert result.outcome.effect_verified
            else:
                assert result.outcome is None and result.sent is False
            if one.group == BORROWED:
                assert result.guard_reasons == (Reason.APPROVAL_BINDING_MISMATCH,)
        for activity, action, context in fleet.calls:
            assert context is not None, activity
            assert (
                context.action_id,
                context.workflow_id,
                context.correlation_id,
                context.causation_id,
                context.trace_id,
            ) == (
                action,
                workflow_id_for(binding_of[action]),
                f"corr-{action}",
                f"cause-{action}",
                f"trace-{action}",
            )
        # Queries and replays above ran the history again; each logged only once.
        logged = [
            record.__dict__["temporal_workflow"]["workflow_id"]
            for record in caplog.records
            if "automation_timing" in record.__dict__
        ]
        assert sorted(logged) == sorted(r.workflow_id for r in results.values())
        assert len(set(logged)) == 50

    binding_of = {one.action: one.flow.case.binding for one in instances}
    engine.run(scenario())
