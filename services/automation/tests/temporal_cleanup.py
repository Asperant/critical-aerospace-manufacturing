"""Failure-path cleanup of a workflow a test started on an existing Temporal."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

from automation.temporal_workflow import (
    ProtectedActionInput,
    ProtectedActionWorkflow,
    WorkflowResult,
    workflow_id_for,
)
from automation.worker import start_protected_action
from temporalio.client import Client, WorkflowHandle
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

CLEANUP_TIMEOUT = timedelta(seconds=10)


async def _terminate(handle: WorkflowHandle[Any, Any], failure: BaseException) -> None:
    """Bounded terminate. It never replaces ``failure``; it only annotates it."""
    try:
        await asyncio.wait_for(
            handle.terminate(
                reason="WP-AUTO-001 live restart test failed",
                rpc_timeout=CLEANUP_TIMEOUT,
            ),
            CLEANUP_TIMEOUT.total_seconds(),
        )
    except Exception as error:
        failure.add_note(
            f"terminate of workflow {handle.id} was not confirmed "
            f"({type(error).__name__}); check that it is not still running"
        )


@contextlib.asynccontextmanager
async def terminated_on_failure(
    handle: WorkflowHandle[Any, Any],
) -> AsyncIterator[None]:
    """Do not leave this test's workflow running on a shared service if it fails.

    ``terminate``, not ``cancel``: a cancellation needs a live worker to act on it.
    The test's own failure is always the one raised.
    """
    try:
        yield
    except BaseException as failure:
        await _terminate(handle, failure)
        raise


def _is_id_conflict(error: BaseException) -> bool:
    return isinstance(error, WorkflowAlreadyStartedError) or (
        isinstance(error, RPCError) and error.status == RPCStatusCode.ALREADY_EXISTS
    )


@contextlib.asynccontextmanager
async def started_protected_action(
    client: Client, request: ProtectedActionInput, *, task_queue: str
) -> AsyncIterator[WorkflowHandle[ProtectedActionWorkflow, WorkflowResult]]:
    """Start the action's workflow with cleanup armed from before the start.

    A start whose response is lost may still have been accepted, so a handle is taken
    by the deterministic ID before the start is sent. An ID conflict means the
    workflow is not this caller's: it is left alone.
    """
    by_id = client.get_workflow_handle(workflow_id_for(request.binding))
    try:
        handle = await start_protected_action(client, request, task_queue=task_queue)
    except BaseException as failure:
        if not _is_id_conflict(failure):
            await _terminate(by_id, failure)
        raise
    async with terminated_on_failure(by_id):
        yield handle
