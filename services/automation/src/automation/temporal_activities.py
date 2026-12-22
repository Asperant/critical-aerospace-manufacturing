"""Temporal activities around the injected workflow activities (WP-AUTO-001).

Each restores the carried context, then runs the guard off the worker's event loop.

Evaluation time of a submit. Approval validity and command freshness are judged
with one clock only: the worker's injected trusted UTC clock, read in the submit
activity at the moment of evaluation. Workflow and server timestamps are logged for
diagnosis and grant nothing, so a late or restarted worker cannot reuse an old
timestamp and a server running ahead cannot make a future approval valid. No skew
tolerance is added. The clock is trusted as injected, not attested here, and
simulation time is never used.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Any, TypeVar

from temporalio import activity

from automation.activity_context import restored
from automation.outcome import Attempt
from automation.temporal_workflow import (
    REQUEST_APPROVAL,
    SUBMIT,
    VALIDATE,
    VERIFY,
    ApprovalInput,
    SubmitInput,
    ValidateInput,
    ValidateOutput,
    VerifyInput,
)
from automation.workflow import SubmitReport, WorkflowActivities

Clock = Callable[[], datetime]
T = TypeVar("T")


async def _off_loop(work: Coroutine[Any, Any, T]) -> T:
    return await asyncio.to_thread(asyncio.run, work)


class ProtectedActionActivities:
    def __init__(
        self, activities: WorkflowActivities, *, clock: Clock, worker_identity: str
    ) -> None:
        if activities is None or clock is None:
            raise ValueError("activities and a trusted UTC clock are required")
        self._inner = activities
        self._clock = clock
        if not isinstance(worker_identity, str) or not worker_identity:
            raise ValueError("worker identity is required")
        self._worker_identity = worker_identity

    @activity.defn(name=VALIDATE)
    async def validate(self, request: ValidateInput) -> ValidateOutput:
        with restored(
            request.context, request.binding, worker_identity=self._worker_identity
        ):
            fact = await _off_loop(
                self._inner.validate(request.binding, request.command)
            )
            return ValidateOutput(fact)

    @activity.defn(name=REQUEST_APPROVAL)
    async def request_approval(self, request: ApprovalInput) -> str:
        with restored(
            request.context, request.binding, worker_identity=self._worker_identity
        ):
            return await _off_loop(self._inner.request_approval(request.binding))

    @activity.defn(name=SUBMIT)
    async def submit(self, request: SubmitInput) -> SubmitReport:
        with restored(
            request.context, request.binding, worker_identity=self._worker_identity
        ):

            def attempt() -> Coroutine[Any, Any, SubmitReport]:
                now = self._clock()  # read here: after any queue or thread delay
                activity.logger.info(
                    "submit evaluation: clock=%s workflow=%s server_started=%s",
                    now,
                    request.workflow_time,
                    activity.info().started_time,
                )
                return self._inner.submit(
                    request.binding,
                    request.command,
                    approval_required=request.approval_required,
                    now=now,
                )

            return await asyncio.to_thread(lambda: asyncio.run(attempt()))

    @activity.defn(name=VERIFY)
    async def verify(self, request: VerifyInput) -> Attempt:
        with restored(
            request.context, request.binding, worker_identity=self._worker_identity
        ):
            return await _off_loop(self._inner.verify(request.request))

    def all(self) -> list[Callable[..., Any]]:
        return [self.validate, self.request_approval, self.submit, self.verify]


__all__ = ["Clock", "ProtectedActionActivities"]
