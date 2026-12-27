"""Replay-deterministic context carried by a workflow (CHG-035 BIND-EVT002-TEMPORAL).

World, correlation, causation, trace and time are explicit workflow input, kept as
received. Optional authoritative branch_id (CHG-145) is preserved when supplied
and verified against command metadata when both exist; omitted legacy runs keep
branch_id=None without defaulting. No header is added and nothing here grants
identity or authority. Time is either a UTC instant or simulation seconds on a
named run, never both and never converted; neither is used as a clock. This module
stays free of the contract registry so the workflow sandbox can load it;
``activity_context`` restores the shared ``SimulationTime`` type.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from automation.model import ActionBinding, ident, utc


class ContextError(ValueError):
    """A context is malformed or does not belong to the action it travels with."""


@dataclass(frozen=True)
class WorkflowContext:
    world_id: str
    correlation_id: str
    #: The hop that caused this workflow; a command carries its own causation.
    causation_id: str | None
    trace_id: str
    utc_time: datetime | None = None
    simulation_seconds: float | None = None
    simulation_run_id: str | None = None
    branch_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("world_id", "correlation_id", "trace_id"):
            if not ident(getattr(self, name)):
                raise ContextError(f"{name}: identifier required")
        if self.causation_id is not None and not ident(self.causation_id):
            raise ContextError("causation_id: identifier or None required")
        if self.branch_id is not None and not ident(self.branch_id):
            raise ContextError("branch_id: identifier or None required")
        simulation = (self.simulation_seconds, self.simulation_run_id)
        if (self.utc_time is None) == (simulation == (None, None)):
            raise ContextError("exactly one of UTC time and simulation time")
        if self.utc_time is not None:
            if not utc(self.utc_time):
                raise ContextError("utc_time: aware UTC instant required")
            return
        seconds = self.simulation_seconds
        if (
            seconds is None
            or isinstance(seconds, bool)
            or not isinstance(seconds, int | float)
            or not ident(self.simulation_run_id)
        ):
            raise ContextError("simulation time needs finite seconds and a run")
        try:
            finite = math.isfinite(seconds)
        except OverflowError:
            finite = False
        if not finite:
            raise ContextError("simulation time needs finite seconds and a run")

    def require_matches(
        self, binding: ActionBinding, command: Mapping[str, Any]
    ) -> None:
        """Same world, correlation, and (if present) branch as the action.

        Causation ids are distinct hops and are not compared.
        """
        if not self.world_id == binding.world_id == command.get("world_id"):
            raise ContextError("world does not match the action")
        if self.correlation_id != command.get("correlation_id"):
            raise ContextError("correlation_id does not match the command")
        if (
            "branch_id" in command
            and command.get("branch_id") is not None
            and (self.branch_id is None or self.branch_id != command.get("branch_id"))
        ):
            raise ContextError("branch does not match the action")


__all__ = ["ContextError", "WorkflowContext"]
