"""The typed input of the CP-SAT model: a scheduling problem the caller states in full.

Every number the model uses is an explicit, strictly typed input: processing ticks,
route order, eligible machines, capacity, fixed unavailability windows, release and
due ticks, holds and the horizon. Nothing here is read from Core, defaulted or filled in,
because the published ``core.scheduling-snapshot.v1`` carries none of the processing times,
capacities, maintenance windows or holds the model needs. Until those producers exist a
caller supplies them (development fixtures, a benchmark instance); an adapter from the
snapshot is deliberately not built.
"""

from __future__ import annotations

from dataclasses import dataclass

from manufacturing_scheduler.errors import InvalidProblemError
from manufacturing_scheduler.validation import require_int, require_text

MAX_JOBS = 250  # SP-STRESS lot ceiling (NFR-CAP-007)
#: A separate workload-shape bound: the canonical stress route composition is open.
MAX_OPERATIONS = 1_000
MAX_MACHINES = 100  # SP-STRESS tool ceiling (NFR-CAP-007)
MAX_TICKS = 1_000_000


def _tick(value: object, name: str, *, minimum: int = 0) -> int:
    return require_int(
        value, name, minimum=minimum, maximum=MAX_TICKS, error=InvalidProblemError
    )


@dataclass(frozen=True, slots=True)
class Window:
    """A fixed ``[start, end)`` interval in which a machine cannot start or run work."""

    start_tick: int
    end_tick: int

    def __post_init__(self) -> None:
        start = _tick(self.start_tick, "window.start_tick")
        end = _tick(self.end_tick, "window.end_tick", minimum=start + 1)
        if end <= start:
            raise InvalidProblemError("window must end after it starts")


@dataclass(frozen=True, slots=True)
class Machine:
    machine_id: str
    capacity: int
    unavailable: tuple[Window, ...]

    def __post_init__(self) -> None:
        require_text(self.machine_id, "machine_id", error=InvalidProblemError)
        require_int(
            self.capacity, "capacity", minimum=1, maximum=100, error=InvalidProblemError
        )
        if not isinstance(self.unavailable, tuple) or not all(
            isinstance(w, Window) for w in self.unavailable
        ):
            raise InvalidProblemError("unavailable must be a tuple of Window")
        ordered = sorted(self.unavailable, key=lambda w: w.start_tick)
        if any(
            a.end_tick > b.start_tick
            for a, b in zip(ordered, ordered[1:], strict=False)
        ):
            raise InvalidProblemError("unavailability windows must not overlap")


@dataclass(frozen=True, slots=True)
class Operation:
    """One route step. ``eligible_machine_ids`` may be empty: that is reported, not hidden."""

    operation_id: str
    duration_ticks: int
    eligible_machine_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        require_text(self.operation_id, "operation_id", error=InvalidProblemError)
        _tick(self.duration_ticks, "duration_ticks", minimum=1)
        if not isinstance(self.eligible_machine_ids, tuple):
            raise InvalidProblemError("eligible_machine_ids must be a tuple")
        for machine_id in self.eligible_machine_ids:
            require_text(machine_id, "eligible machine id", error=InvalidProblemError)
        if len(set(self.eligible_machine_ids)) != len(self.eligible_machine_ids):
            raise InvalidProblemError("eligible machine ids must be unique")


@dataclass(frozen=True, slots=True)
class Job:
    """A lot's remaining route in order (re-entrant routes repeat a machine freely).

    ``held`` is an explicit input: a held lot is not a dispatch candidate (SCH-INV-05),
    so it is left out of the model and reported, never scheduled around.
    """

    job_id: str
    operations: tuple[Operation, ...]
    release_tick: int
    due_tick: int
    held: bool

    def __post_init__(self) -> None:
        require_text(self.job_id, "job_id", error=InvalidProblemError)
        if not isinstance(self.operations, tuple) or not self.operations:
            raise InvalidProblemError("a job needs at least one operation")
        if not all(isinstance(op, Operation) for op in self.operations):
            raise InvalidProblemError("operations must be Operation values")
        _tick(self.release_tick, "release_tick")
        _tick(self.due_tick, "due_tick")
        if type(self.held) is not bool:
            raise InvalidProblemError("held must be a bool")
        ids = [op.operation_id for op in self.operations]
        if len(set(ids)) != len(ids):
            raise InvalidProblemError("operation ids must be unique within a job")


@dataclass(frozen=True, slots=True)
class SchedulingProblem:
    tick_unit: str
    horizon_ticks: int
    machines: tuple[Machine, ...]
    jobs: tuple[Job, ...]

    def __post_init__(self) -> None:
        require_text(self.tick_unit, "tick_unit", error=InvalidProblemError)
        _tick(self.horizon_ticks, "horizon_ticks", minimum=1)
        if not isinstance(self.machines, tuple) or not isinstance(self.jobs, tuple):
            raise InvalidProblemError("machines and jobs must be tuples")
        if not (1 <= len(self.machines) <= MAX_MACHINES) or not (
            1 <= len(self.jobs) <= MAX_JOBS
        ):
            raise InvalidProblemError("machine or job count is out of bounds")
        if not all(isinstance(m, Machine) for m in self.machines) or not all(
            isinstance(j, Job) for j in self.jobs
        ):
            raise InvalidProblemError("machines and jobs must be typed values")
        machine_ids = [m.machine_id for m in self.machines]
        job_ids = [j.job_id for j in self.jobs]
        if len(set(machine_ids)) != len(machine_ids) or len(set(job_ids)) != len(
            job_ids
        ):
            raise InvalidProblemError("machine and job ids must be unique")
        if sum(len(j.operations) for j in self.jobs) > MAX_OPERATIONS:
            raise InvalidProblemError("operation count is out of bounds")
        known = set(machine_ids)
        for job in self.jobs:
            for op in job.operations:
                if not set(op.eligible_machine_ids) <= known:
                    raise InvalidProblemError("an operation names an unknown machine")
