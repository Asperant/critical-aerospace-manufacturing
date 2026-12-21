"""Deterministic heuristic fallback schedule (WP-SCH-005, FR-SCH-012).

``heuristic_schedule`` places a caller-stated problem without CP-SAT. Lots go in
FIFO order (release tick, then job ID), each operation in route order on the eligible
machine where it can start earliest (then machine ID). Its work is bounded by the
problem type's size limits and it reads no clock.

The answer is a candidate or an explicit failure. It is not independently validated,
grants no execution eligibility and does not try to keep a previous plan: only fixed
commitments are honoured. ``NOT_PLACED_WITHIN_HORIZON`` means this rule found no
room, not that the problem is infeasible.
"""

from __future__ import annotations

from bisect import insort
from dataclasses import dataclass
from enum import StrEnum

from manufacturing_scheduler.cpsat import Commitment, Placement
from manufacturing_scheduler.cpsat_problem import Job, Machine, SchedulingProblem
from manufacturing_scheduler.errors import InvalidProblemError

METHOD = "FIFO_EARLIEST_FEASIBLE"
#: A machine's load changes as sorted ``(tick, delta)``; releases sort first.
_Load = list[tuple[int, int]]


class FallbackStatus(StrEnum):
    CANDIDATE = "CANDIDATE"
    NO_CANDIDATE = "NO_CANDIDATE"


class FallbackReason(StrEnum):
    HOLD_BLOCKING_PRODUCTION = "HOLD_BLOCKING_PRODUCTION"
    NO_ELIGIBLE_RESOURCE = "NO_ELIGIBLE_RESOURCE"
    FIXED_WORK_CONFLICT = "FIXED_WORK_CONFLICT"
    NOT_PLACED_WITHIN_HORIZON = "NOT_PLACED_WITHIN_HORIZON"


@dataclass(frozen=True, slots=True)
class FallbackResult:
    status: FallbackStatus
    placements: tuple[Placement, ...]  # all unheld work, or nothing
    reason: FallbackReason | None
    subject_id: str | None
    held_job_ids: tuple[str, ...]
    method: str = METHOD


def _earliest(
    load: _Load, capacity: int, low: int, duration: int, horizon: int
) -> int | None:
    """The first start from ``low`` with a free slot for ``duration`` ticks."""
    start, used = low, 0
    for tick, delta in load:
        if used >= capacity:
            start = max(start, tick)
        elif tick >= start + duration:
            break
        used += delta
    return start if start + duration <= horizon else None


def _occupy(load: _Load, start: int, end: int, slots: int) -> None:
    insort(load, (start, slots))
    insort(load, (end, -slots))


def _blocked(machine: Machine) -> _Load:
    load: _Load = []
    for window in machine.unavailable:
        _occupy(load, window.start_tick, window.end_tick, machine.capacity)
    return load


def heuristic_schedule(
    problem: SchedulingProblem, *, commitments: tuple[Commitment, ...] = ()
) -> FallbackResult:
    """A complete candidate for every unheld job, or an explicit failure."""
    if not isinstance(problem, SchedulingProblem):
        raise InvalidProblemError("a SchedulingProblem is required")
    held = tuple(j.job_id for j in problem.jobs if j.held)

    def failed(reason: FallbackReason, subject: str) -> FallbackResult:
        return FallbackResult(FallbackStatus.NO_CANDIDATE, (), reason, subject, held)

    jobs: list[Job] = sorted(
        (j for j in problem.jobs if not j.held),
        key=lambda j: (j.release_tick, j.job_id),
    )
    if not jobs:
        return failed(FallbackReason.HOLD_BLOCKING_PRODUCTION, held[0])
    operations = {(j.job_id, o.operation_id): o for j in jobs for o in j.operations}
    fixed: dict[tuple[str, str], Commitment] = {}
    for item in commitments:
        if not isinstance(item, Commitment):
            raise InvalidProblemError("commitments must be Commitment values")
        key = (item.job_id, item.operation_id)
        if key not in operations:
            raise InvalidProblemError("a commitment must name one planned operation")
        if not item.fixed:
            continue
        if key in fixed or item.machine_id not in operations[key].eligible_machine_ids:
            raise InvalidProblemError("a fixed commitment needs one eligible machine")
        fixed[key] = item

    machines = {m.machine_id: m for m in problem.machines}
    loads = {m.machine_id: _blocked(m) for m in problem.machines}
    horizon = problem.horizon_ticks
    # Work that cannot move takes its slot before anything else is placed.
    for key, item in sorted(fixed.items()):
        duration = operations[key].duration_ticks
        load = loads[item.machine_id]
        capacity = machines[item.machine_id].capacity
        start = item.start_tick
        if _earliest(load, capacity, start, duration, horizon) != start:
            return failed(FallbackReason.FIXED_WORK_CONFLICT, key[1])
        _occupy(load, start, start + duration, 1)

    placements: list[Placement] = []
    for job in jobs:
        previous_end = 0
        for op in job.operations:
            key = (job.job_id, op.operation_id)
            kept = fixed.get(key)
            if kept is not None:
                # Running work may predate its release, never its predecessor.
                if kept.start_tick < previous_end:
                    return failed(FallbackReason.FIXED_WORK_CONFLICT, op.operation_id)
                start, machine_id = kept.start_tick, kept.machine_id
            else:
                # Fixed work before the release does not release what follows it.
                ready = max(job.release_tick, previous_end)
                if not op.eligible_machine_ids:
                    return failed(FallbackReason.NO_ELIGIBLE_RESOURCE, op.operation_id)
                found = [
                    (at, name)
                    for name in op.eligible_machine_ids
                    if (
                        at := _earliest(
                            loads[name],
                            machines[name].capacity,
                            ready,
                            op.duration_ticks,
                            horizon,
                        )
                    )
                    is not None
                ]
                if not found:
                    return failed(
                        FallbackReason.NOT_PLACED_WITHIN_HORIZON, op.operation_id
                    )
                start, machine_id = min(found)
                _occupy(loads[machine_id], start, start + op.duration_ticks, 1)
            previous_end = start + op.duration_ticks
            placements.append(
                Placement(job.job_id, op.operation_id, machine_id, start, previous_end)
            )
    return FallbackResult(
        FallbackStatus.CANDIDATE, tuple(placements), None, None, held
    )
