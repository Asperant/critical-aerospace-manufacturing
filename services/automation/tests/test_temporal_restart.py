"""A worker process is killed and replaced while a workflow is in flight.

The engine is the SDK test server and Core is a file, so these are restart
mechanics on doubles: not TEST-AUTO-RESTART-001 acceptance and not DEP-095.

The whole worker (workflow and activity) is SIGKILLed, and both workers are the
shipped ``build_worker``, which keeps no workflow cache. So this shows that a
replacement replays durable history. It shows nothing about cached/sticky failover:
with the SDK default cache, the replacement never received the next workflow task on
SDK test server 1.42.0 (cause not established).
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from automation import OutcomeState, WorkflowState
from automation.temporal_workflow import ProtectedActionWorkflow
from automation.worker import start_protected_action
from temporal_server import Engine
from temporal_worker_process import bound_flow
from temporalio.worker import Replayer
from test_temporal_workflow import WAITING, request_for

WORKER = str(Path(__file__).with_name("temporal_worker_process.py"))


class Processes:
    """Worker processes started by one test; each is killed when it ends."""

    def __init__(self, engine: Engine, state: Path, action: str, queue: str) -> None:
        self.host = engine.env.client.service_client.config.target_host
        self.state = state
        self.arguments = (queue, action)

    @contextmanager
    def worker(self, mode: str) -> Iterator[subprocess.Popen[bytes]]:
        queue, action = self.arguments
        command = [sys.executable, "-B", WORKER, self.host, queue]
        command += [str(self.state), mode, action]
        environment = os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)}
        process = subprocess.Popen(command, env=environment)
        try:
            yield process
        finally:
            process.kill()  # SIGKILL: no graceful shutdown
            process.wait(30)

    async def until(self, name: str) -> None:
        for _ in range(1200):
            if (self.state / name).exists():
                return
            await asyncio.sleep(0.025)
        raise AssertionError(f"worker never wrote {name}")

    @property
    def sends(self) -> int:
        path = self.state / "sends"
        return len(path.read_text().splitlines()) if path.exists() else 0


async def started(engine: Engine, tmp_path: Path, **changes: Any) -> Any:
    action = f"act-{uuid.uuid4().hex[:12]}"
    queue = f"q-{uuid.uuid4()}"
    handle = await start_protected_action(
        engine.env.client,
        request_for(bound_flow(action), **changes),
        task_queue=queue,
    )
    return handle, Processes(engine, tmp_path, action, queue)


async def waiting(handle: Any) -> None:
    for _ in range(400):
        seen = await handle.query(ProtectedActionWorkflow.lifecycle)
        if WAITING in seen:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("never waited for approval")


async def finished(handle: Any) -> Any:
    result = await handle.result()
    history = await handle.fetch_history()
    await Replayer(workflows=[ProtectedActionWorkflow]).replay_workflow(history)
    return result


def test_the_approval_wait_survives_a_killed_worker(
    engine: Engine, tmp_path: Path
) -> None:
    async def scenario() -> None:
        handle, processes = await started(engine, tmp_path)
        with processes.worker("first"):
            await processes.until("ready-first")
            await waiting(handle)
        with processes.worker("second"):
            await processes.until("ready-second")
            await handle.signal(ProtectedActionWorkflow.decision_recorded, "req-1")
            result = await finished(handle)
        assert result.state is WorkflowState.COMPLETED and processes.sends == 1

    engine.run(scenario())


@pytest.mark.parametrize(
    ("mode", "sends", "state", "outcome"),
    [
        (
            "hang-after-send",
            1,
            WorkflowState.COMPLETED,
            OutcomeState.VERIFIED_SUCCESS,
        ),
        (
            "hang-before-send",
            0,
            WorkflowState.MANUAL_INTERVENTION_REQUIRED,
            OutcomeState.UNKNOWN_VERIFY_REQUIRED,
        ),
    ],
)
def test_a_worker_killed_inside_submit_is_verified_and_never_resent(
    engine: Engine,
    tmp_path: Path,
    mode: str,
    sends: int,
    state: WorkflowState,
    outcome: OutcomeState,
) -> None:
    async def scenario() -> None:
        handle, processes = await started(engine, tmp_path, submit_timeout_seconds=5.0)
        with processes.worker(mode):
            await processes.until(f"ready-{mode}")
            await waiting(handle)
            await handle.signal(ProtectedActionWorkflow.decision_recorded, "req-1")
            await processes.until("reached")
        with processes.worker("replacement"):
            await processes.until("ready-replacement")
            result = await finished(handle)
        assert (result.state, result.outcome.state) == (state, outcome)
        assert result.sent is None and result.outcome.core_outcome == "UNRESOLVED"
        assert processes.sends == sends  # the replacement never sent again

    engine.run(scenario())
