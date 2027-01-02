"""Opt-in restart check against an explicitly configured real Temporal service.

The Temporal server and workflow history are real. Activity ports use the same
file-backed test doubles as the SDK restart tests; this is not Core, approval-service
or E2E-01 acceptance. The test never starts or stops a service.

The worker is SIGKILLed while waiting for approval, inside a submit before and after
the send, and inside the effect verification. Expected ends match the SDK restart tests.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from automation import OutcomeState, WorkflowState
from automation.temporal_workflow import ProtectedActionWorkflow
from temporal_cleanup import started_protected_action
from temporal_worker_process import bound_flow
from temporalio.client import Client
from temporalio.worker import Replayer
from test_temporal_workflow import WAITING, request_for

pytestmark = pytest.mark.integration

WORKER = str(Path(__file__).with_name("temporal_worker_process.py"))


class LiveProcesses:
    def __init__(self, state: Path, action: str, queue: str, host: str, namespace: str):
        self.state = state
        self.arguments = (host, namespace, queue, action)

    def worker(self, mode: str) -> subprocess.Popen[bytes]:
        host, namespace, queue, action = self.arguments
        command = [
            sys.executable,
            "-B",
            WORKER,
            host,
            namespace,
            queue,
            str(self.state),
            mode,
            action,
        ]
        environment = os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)}
        return subprocess.Popen(command, env=environment)

    def until(
        self, name: str, process: subprocess.Popen[bytes], timeout: float = 30
    ) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if (self.state / name).exists():
                return
            if process.poll() is not None:
                raise AssertionError(
                    f"worker exited before writing {name}: {process.returncode}"
                )
            time.sleep(0.025)
        raise AssertionError(f"worker never wrote {name}")

    @staticmethod
    def stop(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)

    @property
    def sends(self) -> int:
        path = self.state / "sends"
        return len(path.read_text().splitlines()) if path.exists() else 0


# first worker mode -> request changes, then the expected end: state, outcome, sends
RESTART_POINTS: dict[str, tuple[dict[str, Any], WorkflowState, OutcomeState, int]] = {
    "approval-wait": ({}, WorkflowState.COMPLETED, OutcomeState.VERIFIED_SUCCESS, 1),
    "hang-before-send": (
        {"submit_timeout_seconds": 5.0},
        WorkflowState.MANUAL_INTERVENTION_REQUIRED,
        OutcomeState.UNKNOWN_VERIFY_REQUIRED,
        0,
    ),
    "hang-after-send": (
        {"submit_timeout_seconds": 5.0},
        WorkflowState.COMPLETED,
        OutcomeState.VERIFIED_SUCCESS,
        1,
    ),
    "hang-in-verify": (
        {"activity_timeout_seconds": 5.0, "verify_attempts": 2},
        WorkflowState.COMPLETED,
        OutcomeState.VERIFIED_SUCCESS,
        1,
    ),
}


@pytest.mark.parametrize("point", RESTART_POINTS)
def test_worker_sigkill_is_survived_on_real_temporal(
    tmp_path: Path, point: str
) -> None:
    host = os.environ.get("CAP_AUTO001_TEMPORAL_TARGET")
    namespace = os.environ.get("CAP_AUTO001_TEMPORAL_NAMESPACE")
    if host is None:
        pytest.skip("set CAP_AUTO001_TEMPORAL_TARGET for a live Temporal run")
    if not namespace:
        pytest.fail("CAP_AUTO001_TEMPORAL_NAMESPACE is required with a live target")
        return

    async def scenario() -> dict[str, Any]:
        client = await Client.connect(host, namespace=namespace)
        action = f"auto001-restart-{uuid.uuid4().hex}"
        queue = f"auto001-restart-{uuid.uuid4().hex}"
        changes, state, outcome, sends = RESTART_POINTS[point]
        request = request_for(bound_flow(action), **changes)
        killed_in_activity = point != "approval-wait"
        async with started_protected_action(
            client, request, task_queue=queue
        ) as handle:
            processes = LiveProcesses(tmp_path, action, queue, host, namespace)
            mode = point if killed_in_activity else "first"
            first = processes.worker(mode)
            try:
                processes.until(f"ready-{mode}", first)
                for _ in range(400):
                    seen = await handle.query(ProtectedActionWorkflow.lifecycle)
                    if WAITING in seen:
                        break
                    await asyncio.sleep(0.05)
                else:
                    raise AssertionError("workflow never waited for approval")
                if killed_in_activity:
                    await handle.signal(
                        ProtectedActionWorkflow.decision_recorded, "req-1"
                    )
                    processes.until("reached", first)
                first_pid = first.pid
            finally:
                processes.stop(first)
            assert first.returncode == -signal.SIGKILL

            replacement = processes.worker("replacement")
            try:
                processes.until("ready-replacement", replacement)
                if not killed_in_activity:
                    await handle.signal(
                        ProtectedActionWorkflow.decision_recorded, "req-1"
                    )
                result = await asyncio.wait_for(handle.result(), timeout=60)
                history = await handle.fetch_history()
                await Replayer(workflows=[ProtectedActionWorkflow]).replay_workflow(
                    history
                )
                description = await handle.describe()
                assert result.state is state
                assert result.outcome is not None
                assert result.outcome.state is outcome
                verified = outcome is OutcomeState.VERIFIED_SUCCESS
                assert result.outcome.effect_verified is verified
                assert processes.sends == sends  # the replacement never sent again
                return {
                    "endpoint": host,
                    "namespace": namespace,
                    "workflow_id": description.id,
                    "run_id": description.run_id,
                    "task_queue": queue,
                    "action_id": action,
                    "first_worker_pid": first_pid,
                    "replacement_worker_pid": replacement.pid,
                    "restart_point": point,
                    "first_worker_termination": "SIGKILL",
                    "approval_wait_observed_before_restart": True,
                    "replacement_worker_completed_workflow": True,
                    "result_state": result.state.value,
                    "outcome_state": result.outcome.state.value,
                    "effect_verified": result.outcome.effect_verified,
                    "send_count": processes.sends,
                    "history_event_count": len(history.events),
                    "history_replay": "PASS",
                }
            finally:
                processes.stop(replacement)

    evidence = asyncio.run(scenario())
    print("CAP_AUTO001_TEMPORAL_RESTART=" + json.dumps(evidence, sort_keys=True))
