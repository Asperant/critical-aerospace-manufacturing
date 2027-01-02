"""A worker in its own process, so that a test can kill it.

Usage: host [namespace] task_queue state_dir mode action_id. Sends are
appended to ``state_dir/sends``, which stands for Core across processes.
``hang-before-send`` and ``hang-after-send`` never return from the submit;
``hang-in-verify`` sends, then never returns from the effect read.
"""

from __future__ import annotations

import asyncio
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from automation import SubmitOutcome, SubmitStatus
from automation.worker import build_worker
from doubles import binding_for
from temporalio.client import Client
from test_outcome import found, twin_for
from test_workflow import NOT_FOUND, Flow


class FileCore:
    def __init__(self, state: Path, mode: str) -> None:
        self.state = state
        self.mode = mode

    def submit(self, command: Any) -> SubmitOutcome:
        if self.mode == "hang-before-send":
            (self.state / "reached").touch()
            time.sleep(600)
        with (self.state / "sends").open("a") as sends:
            sends.write(command["command_id"] + "\n")
        if self.mode == "hang-after-send":
            (self.state / "reached").touch()
            time.sleep(600)
        return SubmitOutcome(SubmitStatus.ACCEPTED, "out-1")


class FileEffects:
    def __init__(self, state: Path, mode: str = "") -> None:
        self.state = state
        self.mode = mode

    def find(self, request: Any) -> Any:
        sent = (self.state / "sends").exists()
        if self.mode == "hang-in-verify" and sent:  # not on the pre-send lookup
            (self.state / "reached").touch()
            time.sleep(600)
        return found(request) if sent else NOT_FOUND


def bound_flow(action: str) -> Flow:
    """The design doubles for one action, with an approval that is valid today."""
    flow = Flow()
    now = datetime.now(UTC)
    flow.case.binding = binding_for(flow.case.command, action_id=action)
    flow.case.change(
        "approval",
        approved_at=now - timedelta(minutes=10),
        expires_at=now + timedelta(minutes=50),
        action_ids=(action,),
    )
    return flow


async def main() -> None:
    arguments = sys.argv[1:]
    if len(arguments) == 5:
        host, queue, state, mode, action = arguments
        namespace = None
    elif len(arguments) == 6:
        host, namespace, queue, state, mode, action = arguments
    else:
        raise ValueError("expected host [namespace] queue state mode action")
    flow = bound_flow(action)
    core = FileCore(Path(state), mode)
    flow.case.submitter = core  # pyright: ignore[reportAttributeAccessIssue]
    flow.core = FileEffects(Path(state), mode)  # pyright: ignore
    twin = type("Twin", (), {"verify": lambda _s, r, e: twin_for(r)})()
    flow.twin = twin  # pyright: ignore[reportAttributeAccessIssue]
    if namespace:
        client = await Client.connect(host, namespace=namespace)
    else:
        client = await Client.connect(host)
    worker = build_worker(
        client,
        task_queue=queue,
        activities=flow.activities(),
        clock=lambda: datetime.now(UTC),
    )
    (Path(state) / f"ready-{mode}").touch()
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
