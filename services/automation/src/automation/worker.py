"""Temporal worker for the protected-action workflow (WP-AUTO-001).

``build_worker`` needs every activity port and a trusted UTC clock. It keeps no
workflow cache (``max_cached_workflows=0``): each workflow task replays the durable
history and no sticky task queue is used. That is the only profile the SDK
component tests validate. Cached/sticky failover, deployment and throughput are
not validated. The command
line entrypoint refuses to start: no real adapter is bound and no authenticated
signalling transport exists, so it never connects to a server.
"""

from __future__ import annotations

import sys

from temporalio.client import Client, WorkflowHandle
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.worker import Worker

from automation.diagnostics import capabilities
from automation.temporal_activities import Clock, ProtectedActionActivities
from automation.temporal_workflow import (
    WORKFLOW_NAME,
    ProtectedActionInput,
    ProtectedActionWorkflow,
    workflow_id_for,
)
from automation.workflow import WorkflowActivities, WorkflowResult


def build_worker(
    client: Client,
    *,
    task_queue: str,
    activities: WorkflowActivities,
    clock: Clock,
) -> Worker:
    if not task_queue:
        raise ValueError("a task queue is required")
    if activities is None or clock is None:
        raise ValueError("activities and a trusted UTC clock are required")
    identity = client.identity
    bound = ProtectedActionActivities(activities, clock=clock, worker_identity=identity)
    return Worker(
        client,
        identity=identity,
        task_queue=task_queue,
        workflows=[ProtectedActionWorkflow],
        activities=bound.all(),
        max_cached_workflows=0,  # see the module docstring
    )


async def start_protected_action(
    client: Client, request: ProtectedActionInput, *, task_queue: str
) -> WorkflowHandle[ProtectedActionWorkflow, WorkflowResult]:
    """Start the one instance of this action. A second start is rejected by the
    engine; that is not proof of the action's outcome anywhere else."""
    request.require_verify_attempts()
    return await client.start_workflow(
        WORKFLOW_NAME,  # by name: ``run`` takes the argument undecoded
        request,
        result_type=WorkflowResult,
        id=workflow_id_for(request.binding),
        task_queue=task_queue,
        id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
        id_conflict_policy=WorkflowIDConflictPolicy.FAIL,
    )


def unavailable_bindings() -> list[str]:
    return [*sorted(capabilities().pending_bindings), "authenticated signalling"]


def main() -> int:
    print(
        "automation worker unavailable; not bound: "
        + ", ".join(unavailable_bindings()),
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
