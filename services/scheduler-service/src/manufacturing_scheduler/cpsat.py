"""OR-Tools CP-SAT model of the hard scheduling constraints (WP-SCH-003, FR-SCH-004/009).

``solve(problem, profile)`` encodes only what the caller states: machine eligibility,
machine capacity, route precedence, fixed maintenance/outage windows, release ticks and
the horizon are hard; held lots are left out (SCH-INV-05); due ticks are not hard (a
hard constraint is never traded for the objective, SCH-INV-03) and enter only the
objective, total tardiness in ticks. That objective is a development objective, not a
canonical ``ObjectiveProfile``.

Solver honesty (SCH-INV-08): ``OPTIMAL`` is returned only when CP-SAT proved optimality.
A solution found when the budget ends is ``TIME_LIMIT_WITH_SOLUTION``; no solution within
the budget is ``FAILED``; infeasibility carries one of the canonical reason codes. The
model's own feasibility is not an independent validation: whether a schedule is
acceptable is for the independent validator, which this module neither imports nor feeds.

Missing inputs (capacity, durations, windows, holds, later route steps are not in the
published snapshot) are never invented: the problem type requires them explicitly.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import ortools
from ortools.sat.python import cp_model

from manufacturing_scheduler.cpsat_problem import (
    MAX_TICKS,
    Job,
    Machine,
    SchedulingProblem,
)
from manufacturing_scheduler.errors import InvalidProblemError
from manufacturing_scheduler.observability import (
    correlation as scheduler_correlation,
)
from manufacturing_scheduler.observability import (
    record_solve,
    traced_operation,
)
from manufacturing_scheduler.validation import require_int, require_text

OBJECTIVE = "TOTAL_TARDINESS_TICKS"
#: Used when commitments or a tardiness weight shape the objective (rescheduling).
WEIGHTED_OBJECTIVE = "WEIGHTED_TARDINESS_PLUS_STABILITY"
MAX_WEIGHT = 1_000_000
SOLVER_VERSION = ortools.__version__


class SolveStatus(StrEnum):
    """The canonical solver statuses this model can return (docs/02 Solver Honesty)."""

    OPTIMAL = "OPTIMAL"
    INFEASIBLE = "INFEASIBLE"
    TIME_LIMIT_WITH_SOLUTION = "TIME_LIMIT_WITH_SOLUTION"
    FAILED = "FAILED"


class InfeasibilityReason(StrEnum):
    NO_ELIGIBLE_RESOURCE = "NO_ELIGIBLE_RESOURCE"
    ALL_RESOURCES_UNAVAILABLE = "ALL_RESOURCES_UNAVAILABLE"
    MANDATORY_CONSTRAINT_CONFLICT = "MANDATORY_CONSTRAINT_CONFLICT"
    HOLD_BLOCKING_PRODUCTION = "HOLD_BLOCKING_PRODUCTION"
    MAINTENANCE_CONFLICT = "MAINTENANCE_CONFLICT"
    # IMPOSSIBLE_DUE_DATE is canonical too but never arises here: due ticks are not hard.


class ProfileMode(StrEnum):
    OPERATIONAL = "OPERATIONAL"  # a hard solve-time budget for a live decision
    BENCHMARK = "BENCHMARK"  # a longer budget for algorithm-quality research


@dataclass(frozen=True, slots=True)
class SolverProfile:
    """Explicit, deterministic solver configuration; no budget or seed is defaulted."""

    mode: ProfileMode
    time_limit_seconds: float
    num_workers: int
    random_seed: int

    def __post_init__(self) -> None:
        if not isinstance(self.mode, ProfileMode):
            raise InvalidProblemError("mode must be a ProfileMode")
        limit = self.time_limit_seconds
        if isinstance(limit, bool) or not isinstance(limit, int | float):
            raise InvalidProblemError("time_limit_seconds must be a number")
        if not 0 < limit <= 86_400 or limit != limit:
            raise InvalidProblemError("time_limit_seconds must be in (0, 86400]")
        require_int(
            self.num_workers,
            "num_workers",
            minimum=1,
            maximum=64,
            error=InvalidProblemError,
        )
        require_int(
            self.random_seed,
            "random_seed",
            minimum=0,
            maximum=2**31 - 1,
            error=InvalidProblemError,
        )


@dataclass(frozen=True, slots=True)
class Placement:
    job_id: str
    operation_id: str
    machine_id: str
    start_tick: int
    end_tick: int


@dataclass(frozen=True, slots=True)
class Commitment:
    """A prior placement of one operation.

    ``fixed`` keeps its machine and start exactly, even a start before the job's
    release (work already running). Otherwise moving it costs ``machine_cost`` once
    for another machine and ``shift_cost`` per tick of changed start.
    """

    job_id: str
    operation_id: str
    machine_id: str
    start_tick: int
    fixed: bool
    machine_cost: int
    shift_cost: int

    def __post_init__(self) -> None:
        for name in ("job_id", "operation_id", "machine_id"):
            require_text(getattr(self, name), name, error=InvalidProblemError)
        for name, maximum in (
            ("start_tick", MAX_TICKS),
            ("machine_cost", MAX_WEIGHT),
            ("shift_cost", MAX_WEIGHT),
        ):
            require_int(
                getattr(self, name),
                name,
                minimum=0,
                maximum=maximum,
                error=InvalidProblemError,
            )
        if type(self.fixed) is not bool:
            raise InvalidProblemError("fixed must be a bool")


@dataclass(frozen=True, slots=True)
class SolveResult:
    status: SolveStatus
    placements: tuple[Placement, ...]
    objective_ticks: int | None
    bound_ticks: int | None
    infeasibility_reason: InfeasibilityReason | None
    subject_id: str | None  # the job, operation or machine that explains the reason
    held_job_ids: tuple[str, ...]
    detail: str | None  # a diagnostic for FAILED, not a canonical reason
    profile: SolverProfile
    objective: str = OBJECTIVE
    solver_version: str = SOLVER_VERSION
    wall_time_ms: int = field(default=0, compare=False)


def map_status(cp_status: Any) -> tuple[SolveStatus, str | None]:
    """CP-SAT status to the canonical status; ``OPTIMAL`` only if optimality was proven."""
    if cp_status == cp_model.OPTIMAL:
        return SolveStatus.OPTIMAL, None
    if cp_status == cp_model.FEASIBLE:
        return SolveStatus.TIME_LIMIT_WITH_SOLUTION, None
    if cp_status == cp_model.INFEASIBLE:
        return SolveStatus.INFEASIBLE, None
    if cp_status == cp_model.UNKNOWN:
        return SolveStatus.FAILED, "NO_SOLUTION_WITHIN_BUDGET"
    return SolveStatus.FAILED, "MODEL_INVALID"


def _gaps(machine: Machine, start: int, end: int) -> list[tuple[int, int]]:
    """Free segments of ``[start, end)`` between the machine's unavailability windows."""
    free: list[tuple[int, int]] = []
    cursor = start
    for window in sorted(machine.unavailable, key=lambda w: w.start_tick):
        if window.end_tick <= cursor:
            continue
        if window.start_tick > cursor:
            free.append((cursor, min(window.start_tick, end)))
        cursor = max(cursor, window.end_tick)
        if cursor >= end:
            break
    if cursor < end:
        free.append((cursor, end))
    return [(a, b) for a, b in free if b > a]


def _precheck(
    problem: SchedulingProblem,
    jobs: tuple[Job, ...],
    fixed: frozenset[tuple[str, str]] = frozenset(),
) -> tuple[InfeasibilityReason, str] | None:
    machines = {m.machine_id: m for m in problem.machines}
    for job in jobs:
        pending = [
            o for o in job.operations if (job.job_id, o.operation_id) not in fixed
        ]
        if (
            len(pending) == len(job.operations)
            and job.release_tick + sum(o.duration_ticks for o in pending)
            > problem.horizon_ticks
        ):
            return InfeasibilityReason.MANDATORY_CONSTRAINT_CONFLICT, job.job_id
        for op in pending:
            if not op.eligible_machine_ids:
                return InfeasibilityReason.NO_ELIGIBLE_RESOURCE, op.operation_id
            spans = {
                m: _gaps(machines[m], job.release_tick, problem.horizon_ticks)
                for m in op.eligible_machine_ids
            }
            if all(not gaps for gaps in spans.values()):
                return InfeasibilityReason.ALL_RESOURCES_UNAVAILABLE, op.operation_id
            if all(
                all(b - a < op.duration_ticks for a, b in gaps)
                for gaps in spans.values()
            ):
                return InfeasibilityReason.MAINTENANCE_CONFLICT, op.operation_id
    return None


def _refused(
    problem: SchedulingProblem,
    profile: SolverProfile,
    held: tuple[str, ...],
    reason: InfeasibilityReason,
    subject: str | None,
    started: float,
) -> SolveResult:
    return SolveResult(
        SolveStatus.INFEASIBLE,
        (),
        None,
        None,
        reason,
        subject,
        held,
        None,
        profile,
        wall_time_ms=int((time.monotonic() - started) * 1000),
    )


def _committed(
    jobs: tuple[Job, ...], commitments: tuple[Commitment, ...]
) -> dict[tuple[str, str], Commitment]:
    operations = {(j.job_id, o.operation_id): o for j in jobs for o in j.operations}
    found: dict[tuple[str, str], Commitment] = {}
    for item in commitments:
        key = (item.job_id, item.operation_id)
        operation = operations.get(key)
        if not isinstance(item, Commitment) or operation is None or key in found:
            raise InvalidProblemError("a commitment must name one planned operation")
        if item.fixed and item.machine_id not in operation.eligible_machine_ids:
            raise InvalidProblemError("a fixed commitment needs an eligible machine")
        found[key] = item
    return found


def solve(
    problem: SchedulingProblem,
    profile: SolverProfile,
    *,
    commitments: tuple[Commitment, ...] = (),
    tardiness_weight: int = 1,
    deadline: float | None = None,
    correlation_id: str | None = None,
) -> SolveResult:
    """Solve ``problem`` under ``profile``; raises ``InvalidProblemError`` on bad input types.

    ``deadline`` is a ``time.monotonic`` instant of the caller's decision budget. It
    is read after the model is built and can only shorten the profile's search limit;
    past it no search starts.
    """
    cid = scheduler_correlation(correlation_id)
    started = time.monotonic()
    mode = profile.mode.value if isinstance(profile, SolverProfile) else "UNKNOWN"
    job_count = len(problem.jobs) if isinstance(problem, SchedulingProblem) else 0
    machine_count = (
        len(problem.machines) if isinstance(problem, SchedulingProblem) else 0
    )
    with traced_operation(
        "scheduler.cpsat.solve",
        correlation_id=cid,
        attributes={"mode": mode, "jobs": job_count, "machines": machine_count},
    ):
        try:
            outcome = _solve_inner(
                problem,
                profile,
                commitments=commitments,
                tardiness_weight=tardiness_weight,
                deadline=deadline,
            )
        except InvalidProblemError:
            record_solve(
                correlation_id=cid,
                mode=mode,
                status="INVALID",
                jobs=job_count,
                machines=machine_count,
                duration_ms=(time.monotonic() - started) * 1000.0,
                error_code="INVALID_SCHEDULING_PROBLEM",
            )
            raise
    record_solve(
        correlation_id=cid,
        mode=mode,
        status=outcome.status.value,
        jobs=job_count,
        machines=machine_count,
        duration_ms=(time.monotonic() - started) * 1000.0,
    )
    return outcome


def _solve_inner(
    problem: SchedulingProblem,
    profile: SolverProfile,
    *,
    commitments: tuple[Commitment, ...] = (),
    tardiness_weight: int = 1,
    deadline: float | None = None,
) -> SolveResult:
    if not isinstance(problem, SchedulingProblem) or not isinstance(
        profile, SolverProfile
    ):
        raise InvalidProblemError(
            "a SchedulingProblem and a SolverProfile are required"
        )
    require_int(
        tardiness_weight,
        "tardiness_weight",
        minimum=1,
        maximum=MAX_WEIGHT,
        error=InvalidProblemError,
    )
    started = time.monotonic()
    held = tuple(j.job_id for j in problem.jobs if j.held)
    jobs = tuple(j for j in problem.jobs if not j.held)
    if not jobs:
        return _refused(
            problem,
            profile,
            held,
            InfeasibilityReason.HOLD_BLOCKING_PRODUCTION,
            held[0],
            started,
        )
    prior = _committed(jobs, commitments)
    fixed = frozenset(key for key, item in prior.items() if item.fixed)
    for job in jobs:
        for op in job.operations:
            kept = prior.get((job.job_id, op.operation_id))
            if (
                kept is not None
                and kept.fixed
                and kept.start_tick + op.duration_ticks > problem.horizon_ticks
            ):
                return _refused(
                    problem,
                    profile,
                    held,
                    InfeasibilityReason.MANDATORY_CONSTRAINT_CONFLICT,
                    op.operation_id,
                    started,
                )
    if (found := _precheck(problem, jobs, fixed)) is not None:
        return _refused(problem, profile, held, found[0], found[1], started)

    horizon = problem.horizon_ticks
    model: Any = cp_model.CpModel()
    starts: dict[tuple[str, str], Any] = {}
    chosen: dict[tuple[str, str], dict[str, Any]] = {}
    on_machine: dict[str, list[tuple[Any, int]]] = {
        m.machine_id: [] for m in problem.machines
    }
    tardiness: list[Any] = []
    changes: list[Any] = []
    for job in jobs:
        previous_end: Any = None
        for op in job.operations:
            key = (job.job_id, op.operation_id)
            kept = prior.get(key)
            low, high = job.release_tick, horizon - op.duration_ticks
            if kept is not None and kept.fixed:
                low = high = kept.start_tick
            start = model.NewIntVar(low, high, f"s_{key[0]}_{key[1]}")
            starts[key] = start
            model.Add(start + op.duration_ticks <= horizon)
            if previous_end is not None:
                model.Add(start >= previous_end)
            previous_end = start + op.duration_ticks
            presence: dict[str, Any] = {}
            for machine_id in op.eligible_machine_ids:
                flag = model.NewBoolVar(f"x_{key[0]}_{key[1]}_{machine_id}")
                interval = model.NewOptionalFixedSizeIntervalVar(
                    start, op.duration_ticks, flag, f"i_{key[0]}_{key[1]}_{machine_id}"
                )
                presence[machine_id] = flag
                on_machine[machine_id].append((interval, 1))
            model.AddExactlyOne(list(presence.values()))
            chosen[key] = presence
            if kept is None:
                continue
            if kept.fixed:
                model.Add(presence[kept.machine_id] == 1)
                continue
            if kept.machine_id in presence:
                changes.append(kept.machine_cost * (1 - presence[kept.machine_id]))
            if kept.shift_cost:
                span = max(horizon, kept.start_tick)
                shift = model.NewIntVar(0, span, f"d_{key[0]}_{key[1]}")
                model.AddAbsEquality(shift, start - kept.start_tick)
                changes.append(kept.shift_cost * shift)
        late = model.NewIntVar(0, horizon, f"late_{job.job_id}")
        model.Add(late >= previous_end - job.due_tick)
        tardiness.append(late)
    for machine in problem.machines:
        blocks = [
            (
                model.NewFixedSizeIntervalVar(
                    w.start_tick, w.end_tick - w.start_tick, f"w{i}"
                ),
                machine.capacity,
            )
            for i, w in enumerate(machine.unavailable)
        ]
        items = on_machine[machine.machine_id] + blocks
        if not items:
            continue
        model.AddCumulative(
            [interval for interval, _ in items],
            [demand for _, demand in items],
            machine.capacity,
        )
    model.Minimize(tardiness_weight * sum(tardiness) + sum(changes))
    objective = WEIGHTED_OBJECTIVE if changes or tardiness_weight != 1 else OBJECTIVE

    search_seconds = float(profile.time_limit_seconds)
    if deadline is not None:
        search_seconds = min(search_seconds, deadline - time.monotonic())
    solver: Any = cp_model.CpSolver()
    if search_seconds > 0:
        solver.parameters.max_time_in_seconds = search_seconds
        solver.parameters.num_workers = profile.num_workers
        solver.parameters.random_seed = profile.random_seed
        solver.parameters.log_search_progress = False
        status, detail = map_status(solver.Solve(model))
    else:
        status, detail = map_status(cp_model.UNKNOWN)
    elapsed = int((time.monotonic() - started) * 1000)
    if status is SolveStatus.INFEASIBLE:
        return _refused(
            problem,
            profile,
            held,
            InfeasibilityReason.MANDATORY_CONSTRAINT_CONFLICT,
            None,
            started,
        )
    if status is SolveStatus.FAILED:
        return SolveResult(
            status,
            (),
            None,
            None,
            None,
            None,
            held,
            detail,
            profile,
            wall_time_ms=elapsed,
        )
    placements: list[Placement] = []
    for job in jobs:
        for op in job.operations:
            key = (job.job_id, op.operation_id)
            begin = int(solver.Value(starts[key]))
            machine_id = next(
                m for m, flag in chosen[key].items() if solver.BooleanValue(flag)
            )
            placements.append(
                Placement(
                    job.job_id,
                    op.operation_id,
                    machine_id,
                    begin,
                    begin + op.duration_ticks,
                )
            )
    return SolveResult(
        status,
        tuple(placements),
        int(round(solver.ObjectiveValue())),
        int(round(solver.BestObjectiveBound())),
        None,
        None,
        held,
        None,
        profile,
        objective=objective,
        wall_time_ms=elapsed,
    )
