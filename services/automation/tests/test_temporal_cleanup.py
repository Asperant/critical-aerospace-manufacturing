"""The restart test's failure-path cleanup, on a fake handle: no Temporal is used."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any, cast

import pytest
import temporal_cleanup
from automation.temporal_workflow import workflow_id_for
from temporal_cleanup import started_protected_action, terminated_on_failure
from temporal_worker_process import bound_flow
from temporalio.client import Client, WorkflowHandle
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode
from test_temporal_workflow import request_for


class FakeHandle:
    id = "wf-cleanup"

    def __init__(self, error: Exception | None = None, hang: bool = False) -> None:
        self.error = error
        self.hang = hang
        self.calls: list[dict[str, Any]] = []
        self.abandoned = False

    async def terminate(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        if self.hang:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.abandoned = True
                raise


def run_guarded(
    handle: FakeHandle, failure: BaseException | None
) -> BaseException | None:
    """Run a guarded body; return what came out of the guard."""

    async def scenario() -> BaseException | None:
        try:
            async with terminated_on_failure(cast("WorkflowHandle[Any, Any]", handle)):
                if failure is not None:
                    raise failure
        except BaseException as raised:
            return raised
        return None

    async def bounded() -> BaseException | None:
        return await asyncio.wait_for(scenario(), 5)  # a regression fails, not hangs

    return asyncio.run(bounded())


def test_success_does_not_terminate() -> None:
    handle = FakeHandle()
    assert run_guarded(handle, None) is None
    assert handle.calls == []


@pytest.mark.parametrize(
    "failure", [AssertionError("boom"), asyncio.CancelledError()], ids=repr
)
def test_failure_terminates_once_and_keeps_the_original_error(
    failure: BaseException,
) -> None:
    handle = FakeHandle()
    assert run_guarded(handle, failure) is failure
    (call,) = handle.calls
    assert call["rpc_timeout"] == temporal_cleanup.CLEANUP_TIMEOUT
    assert call["reason"]
    assert not getattr(failure, "__notes__", [])


def test_a_refused_terminate_does_not_replace_the_original_error() -> None:
    failure = AssertionError("boom")
    handle = FakeHandle(error=RuntimeError("refused"))
    assert run_guarded(handle, failure) is failure
    (note,) = failure.__notes__
    assert handle.id in note and "RuntimeError" in note


def test_a_hanging_terminate_is_abandoned_at_the_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(temporal_cleanup, "CLEANUP_TIMEOUT", timedelta(seconds=0.05))
    failure = AssertionError("boom")
    handle = FakeHandle(hang=True)
    assert run_guarded(handle, failure) is failure
    assert handle.abandoned
    (note,) = failure.__notes__
    assert "TimeoutError" in note


class FakeClient:
    """Records the start; the handle is whatever ID the caller asks for."""

    def __init__(
        self, failure: BaseException | None = None, handle: FakeHandle | None = None
    ) -> None:
        self.failure = failure
        self.handle = handle or FakeHandle()
        self.started = object()
        self.sent: list[tuple[str, str]] = []

    def get_workflow_handle(self, workflow_id: str) -> FakeHandle:
        self.sent.append(("handle", workflow_id))
        self.handle.id = workflow_id
        return self.handle

    async def start_workflow(self, *args: Any, **kwargs: Any) -> object:
        self.sent.append(("start", kwargs["id"]))
        if self.failure is not None:
            raise self.failure
        return self.started


def run_started(
    client: FakeClient, failure: BaseException | None = None
) -> tuple[BaseException | None, list[object], str]:
    """Drive the real start helper; return what it raised, yielded and should use."""
    request = request_for(bound_flow("auto001-cleanup-start"))
    yielded: list[object] = []

    async def scenario() -> BaseException | None:
        try:
            async with started_protected_action(
                cast("Client", client), request, task_queue="q"
            ) as handle:
                yielded.append(handle)
                if failure is not None:
                    raise failure
        except BaseException as raised:
            return raised
        return None

    async def bounded() -> BaseException | None:
        return await asyncio.wait_for(scenario(), 5)

    return asyncio.run(bounded()), yielded, workflow_id_for(request.binding)


@pytest.mark.parametrize(
    "lost",
    [
        RPCError("response lost", RPCStatusCode.UNAVAILABLE, b""),
        TimeoutError("response lost"),
        asyncio.CancelledError(),
    ],
    ids=lambda error: type(error).__name__,
)
def test_an_ambiguous_start_failure_terminates_by_the_known_id(
    lost: BaseException,
) -> None:
    client = FakeClient(failure=lost)
    raised, yielded, workflow_id = run_started(client)
    assert raised is lost and yielded == []
    # The handle is taken before the start is sent, both for the same ID.
    assert client.sent == [("handle", workflow_id), ("start", workflow_id)]
    assert len(client.handle.calls) == 1


def test_an_unconfirmed_cleanup_keeps_the_start_error() -> None:
    lost = TimeoutError("response lost")
    absent = RPCError("no such workflow", RPCStatusCode.NOT_FOUND, b"")
    client = FakeClient(failure=lost, handle=FakeHandle(error=absent))
    raised, _, workflow_id = run_started(client)
    assert raised is lost
    (note,) = lost.__notes__
    assert workflow_id in note and "RPCError" in note


@pytest.mark.parametrize(
    "conflict",
    [
        WorkflowAlreadyStartedError("cap-action-other", "ProtectedAction"),
        RPCError("exists", RPCStatusCode.ALREADY_EXISTS, b""),
    ],
    ids=lambda error: type(error).__name__,
)
def test_an_id_conflict_terminates_nothing(conflict: BaseException) -> None:
    client = FakeClient(failure=conflict)
    raised, yielded, _ = run_started(client)
    assert raised is conflict and yielded == []
    assert client.handle.calls == []
    assert not getattr(conflict, "__notes__", [])


@pytest.mark.parametrize("failure", [None, AssertionError("boom")], ids=repr)
def test_after_a_start_only_a_failure_terminates(
    failure: BaseException | None,
) -> None:
    client = FakeClient()
    raised, yielded, _ = run_started(client, failure)
    assert raised is failure
    assert yielded == [client.started]
    assert len(client.handle.calls) == (0 if failure is None else 1)
