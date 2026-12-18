"""CP-SAT hard-constraint model (FR-SCH-004, FR-SCH-009; TEST-SCH-CONSTRAINTS).

Every schedule the solver returns is re-checked by a separate checker written here, and tiny
problems are compared with an exhaustive oracle, so the tests do not trust the model to judge
itself. These are synthetic development problems: not BENCH-SCH-001 or BENCH-PERF-SCH
measurements, not canonical scenarios and not an independent validation.
"""

from __future__ import annotations

import ast
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from manufacturing_scheduler.cpsat import (
    SOLVER_VERSION,
    InfeasibilityReason,
    ProfileMode,
    SolveResult,
    SolverProfile,
    SolveStatus,
    map_status,
    solve,
)
from manufacturing_scheduler.cpsat_problem import (
    Job,
    Machine,
    Operation,
    SchedulingProblem,
    Window,
)
from manufacturing_scheduler.errors import InvalidProblemError
from ortools.sat.python import cp_model

SRC = Path(__file__).resolve().parents[1] / "src" / "manufacturing_scheduler"
PROFILE = SolverProfile(ProfileMode.OPERATIONAL, 20.0, 1, 7)


def op(name: str, ticks: int, *machines: str) -> Operation:
    return Operation(name, ticks, tuple(machines))


def job(
    name: str,
    ops: tuple[Operation, ...],
    release: int = 0,
    due: int = 99,
    held: bool = False,
) -> Job:
    return Job(name, ops, release, due, held)


def machine(name: str, capacity: int = 1, *windows: tuple[int, int]) -> Machine:
    return Machine(name, capacity, tuple(Window(a, b) for a, b in windows))


def problem(
    machines: tuple[Machine, ...], jobs: tuple[Job, ...], horizon: int = 30
) -> SchedulingProblem:
    return SchedulingProblem("tick", horizon, machines, jobs)


# ---- an independent checker of every hard constraint


def violations(p: SchedulingProblem, result: SolveResult) -> list[str]:
    found: list[str] = []
    by_op = {(x.job_id, x.operation_id): x for x in result.placements}
    machines = {m.machine_id: m for m in p.machines}
    expected = {
        (j.job_id, o.operation_id) for j in p.jobs if not j.held for o in j.operations
    }
    if set(by_op) != expected or len(by_op) != len(result.placements):
        found.append("each unheld operation exactly once, held never")
    if sorted(result.held_job_ids) != sorted(j.job_id for j in p.jobs if j.held):
        found.append("held lots are reported")
    for j in p.jobs:
        if j.held:
            continue
        previous_end = j.release_tick
        for o in j.operations:
            x = by_op.get((j.job_id, o.operation_id))
            if x is None:
                continue
            if x.machine_id not in o.eligible_machine_ids:
                found.append(f"eligibility {o.operation_id}")
            if x.end_tick - x.start_tick != o.duration_ticks:
                found.append(f"duration {o.operation_id}")
            if x.start_tick < previous_end:
                found.append(f"precedence/release {o.operation_id}")
            if x.end_tick > p.horizon_ticks:
                found.append(f"horizon {o.operation_id}")
            for w in machines[x.machine_id].unavailable:
                if x.start_tick < w.end_tick and w.start_tick < x.end_tick:
                    found.append(f"maintenance {o.operation_id}")
            previous_end = x.end_tick
    load: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for x in result.placements:
        load[x.machine_id].append((x.start_tick, x.end_tick))
    for name, spans in load.items():
        for tick in {s for s, _ in spans}:
            if sum(1 for s, e in spans if s <= tick < e) > machines[name].capacity:
                found.append(f"capacity {name}@{tick}")
    return found


def tardiness(p: SchedulingProblem, result: SolveResult) -> int:
    end = {(x.job_id, x.operation_id): x.end_tick for x in result.placements}
    return sum(
        max(0, end[(j.job_id, j.operations[-1].operation_id)] - j.due_tick)
        for j in p.jobs
        if not j.held
    )


def solved(p: SchedulingProblem, profile: SolverProfile = PROFILE) -> SolveResult:
    result = solve(p, profile)
    assert result.status is SolveStatus.OPTIMAL, (result.status, result.detail)
    assert violations(p, result) == []
    return result


# ---- an exhaustive oracle for tiny problems


def brute_force(p: SchedulingProblem) -> int | None:
    jobs = [j for j in p.jobs if not j.held]
    ops = [(j, k) for j in jobs for k in range(len(j.operations))]
    machines = {m.machine_id: m for m in p.machines}
    best: list[int | None] = [None]
    placed: list[tuple[str, int, int]] = []

    def free(name: str, start: int, end: int) -> bool:
        m = machines[name]
        if any(start < w.end_tick and w.start_tick < end for w in m.unavailable):
            return False
        used = [(s, e) for n, s, e in placed if n == name and s < end and start < e]
        return all(
            sum(1 for s, e in used if s <= t < e) < m.capacity
            for t in {max(start, s) for s, _ in used} | {start}
        )

    def walk(index: int, ends: dict[str, int]) -> None:
        if index == len(ops):
            total = sum(max(0, ends[j.job_id] - j.due_tick) for j in jobs)
            if best[0] is None or total < best[0]:
                best[0] = total
            return
        j, k = ops[index]
        o = j.operations[k]
        ready = ends.get(j.job_id, j.release_tick)
        for name in o.eligible_machine_ids:
            for start in range(ready, p.horizon_ticks - o.duration_ticks + 1):
                end = start + o.duration_ticks
                if free(name, start, end):
                    placed.append((name, start, end))
                    walk(index + 1, {**ends, j.job_id: end})
                    placed.pop()

    if jobs:
        walk(0, {})
    return best[0]


# ---- hand-checked cases


def test_the_hand_solved_example_is_optimal_and_respects_every_constraint() -> None:
    p = problem(
        (machine("M1", 1, (4, 6)), machine("M2")),
        (
            job("J1", (op("a", 3, "M1", "M2"), op("b", 2, "M1")), due=6),
            job("J2", (op("a", 3, "M1"),), due=5),
            job("J3", (op("a", 1, "M2"),), due=2, held=True),
        ),
        horizon=12,
    )
    result = solved(p)
    assert result.objective_ticks == 2 == result.bound_ticks == tardiness(p, result)
    assert result.held_job_ids == ("J3",)
    assert result.solver_version == SOLVER_VERSION


def test_a_due_date_is_not_a_hard_constraint() -> None:
    p = problem((machine("M1"),), (job("J1", (op("a", 5, "M1"),), due=1),), horizon=10)
    result = solved(p)
    assert (
        result.objective_ticks == 4
    )  # late by four ticks, still scheduled (SCH-INV-03)


def test_capacity_two_runs_two_operations_at_once_capacity_one_cannot() -> None:
    jobs = (job("A", (op("x", 4, "M"),), due=4), job("B", (op("x", 4, "M"),), due=4))
    two = solved(problem((machine("M", 2),), jobs, horizon=8))
    one = solved(problem((machine("M", 1),), jobs, horizon=8))
    assert two.objective_ticks == 0 and one.objective_ticks == 4


def test_an_operation_cannot_straddle_a_maintenance_window() -> None:
    p = problem(
        (machine("M", 1, (2, 5)),), (job("A", (op("x", 3, "M"),), due=3),), horizon=12
    )
    result = solved(p)
    assert result.placements[0].start_tick == 5  # not 0..3 across the window, not 1..4


def test_route_precedence_and_re_entrant_routes_hold() -> None:
    p = problem(
        (machine("M1"), machine("M2")),
        (job("A", (op("a", 2, "M1"), op("b", 2, "M2"), op("c", 2, "M1")), due=6),),
        horizon=12,
    )
    result = solved(p)
    assert [(x.machine_id, x.start_tick) for x in result.placements] == [
        ("M1", 0),
        ("M2", 2),
        ("M1", 4),
    ]


def test_release_ticks_are_respected() -> None:
    p = problem(
        (machine("M"),), (job("A", (op("a", 2, "M"),), release=5, due=7),), horizon=12
    )
    assert solved(p).placements[0].start_tick == 5


def test_a_held_lot_is_never_scheduled_and_releasing_it_changes_the_plan() -> None:
    held = job("H", (op("a", 4, "M"),), due=4, held=True)
    other = job("A", (op("a", 4, "M"),), due=4)
    with_hold = solved(problem((machine("M"),), (held, other), horizon=10))
    assert [x.job_id for x in with_hold.placements] == [
        "A"
    ] and with_hold.objective_ticks == 0
    freed = solved(
        problem((machine("M"),), (job("H", held.operations, 0, 4), other), horizon=10)
    )
    assert {x.job_id for x in freed.placements} == {
        "H",
        "A",
    } and freed.objective_ticks == 4


# ---- infeasibility carries a canonical reason


REASONS: list[tuple[str, SchedulingProblem, InfeasibilityReason, str | None]] = [
    (
        "no eligible machine",
        problem((machine("M"),), (job("A", (op("x", 1),)),)),
        InfeasibilityReason.NO_ELIGIBLE_RESOURCE,
        "x",
    ),
    (
        "every eligible machine is out for the whole horizon",
        problem((machine("M", 1, (0, 30)),), (job("A", (op("x", 1, "M"),)),)),
        InfeasibilityReason.ALL_RESOURCES_UNAVAILABLE,
        "x",
    ),
    (
        "no gap between windows is long enough",
        problem((machine("M", 1, (0, 3), (5, 30)),), (job("A", (op("x", 3, "M"),)),)),
        InfeasibilityReason.MAINTENANCE_CONFLICT,
        "x",
    ),
    (
        "the last free gap ends at the horizon, not at a later window",
        problem(
            (machine("M", 1, (0, 4), (12, 20)),),
            (job("A", (op("x", 7, "M"),)),),
            horizon=10,
        ),
        InfeasibilityReason.MAINTENANCE_CONFLICT,
        "x",
    ),
    (
        "every lot is held",
        problem((machine("M"),), (job("H", (op("x", 1, "M"),), held=True),)),
        InfeasibilityReason.HOLD_BLOCKING_PRODUCTION,
        "H",
    ),
    (
        "a route longer than the horizon",
        problem(
            (machine("M"),), (job("A", (op("x", 6, "M"), op("y", 6, "M"))),), horizon=10
        ),
        InfeasibilityReason.MANDATORY_CONSTRAINT_CONFLICT,
        "A",
    ),
    (
        "two lots that cannot both fit one machine",
        problem(
            (machine("M"),),
            (job("A", (op("x", 6, "M"),)), job("B", (op("x", 6, "M"),))),
            horizon=10,
        ),
        InfeasibilityReason.MANDATORY_CONSTRAINT_CONFLICT,
        None,
    ),
]


@pytest.mark.parametrize(
    ("p", "reason", "subject"),
    [case[1:] for case in REASONS],
    ids=[case[0] for case in REASONS],
)
def test_infeasibility_is_explained_never_bare(
    p: SchedulingProblem, reason: InfeasibilityReason, subject: str | None
) -> None:
    result = solve(p, PROFILE)
    assert result.status is SolveStatus.INFEASIBLE and result.placements == ()
    assert result.infeasibility_reason is reason and result.subject_id == subject
    assert result.objective_ticks is None and result.bound_ticks is None


# ---- solver honesty


def test_a_status_is_optimal_only_when_cp_sat_proved_it() -> None:
    assert map_status(cp_model.OPTIMAL) == (SolveStatus.OPTIMAL, None)
    assert map_status(cp_model.FEASIBLE) == (SolveStatus.TIME_LIMIT_WITH_SOLUTION, None)
    assert map_status(cp_model.INFEASIBLE) == (SolveStatus.INFEASIBLE, None)
    assert map_status(cp_model.UNKNOWN) == (
        SolveStatus.FAILED,
        "NO_SOLUTION_WITHIN_BUDGET",
    )
    assert map_status(cp_model.MODEL_INVALID) == (SolveStatus.FAILED, "MODEL_INVALID")
    assert map_status(-1) == (SolveStatus.FAILED, "MODEL_INVALID")
    assert {s.value for s in SolveStatus} == {
        "OPTIMAL",
        "INFEASIBLE",
        "TIME_LIMIT_WITH_SOLUTION",
        "FAILED",
    }


def test_the_same_problem_and_profile_give_the_same_result_and_any_seed_is_valid() -> (
    None
):
    p = problem(
        (machine("M1"), machine("M2")),
        tuple(
            job(f"J{i}", (op("a", 2 + i % 3, "M1", "M2"), op("b", 2, "M1")), due=6 + i)
            for i in range(4)
        ),
        horizon=40,
    )
    assert solve(p, PROFILE) == solve(p, PROFILE)
    objectives = set()
    for seed in (0, 1, 99):
        result = solved(p, SolverProfile(ProfileMode.BENCHMARK, 20.0, 1, seed))
        objectives.add(result.objective_ticks)
        assert result.profile.random_seed == seed
    assert len(objectives) == 1  # a proven optimum does not depend on the seed


def test_the_profile_reaches_the_solver(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    real: Any = cp_model.CpSolver

    class Spy:
        def __init__(self) -> None:
            self.inner: Any = real()

        def __getattr__(self, name: str) -> Any:
            attribute = getattr(self.inner, name)
            if name != "Solve":
                return attribute

            def solve_and_record(model: Any) -> Any:
                parameters = self.inner.parameters
                seen["time"] = parameters.max_time_in_seconds
                seen["workers"] = parameters.num_workers
                seen["seed"] = parameters.random_seed
                return attribute(model)

            return solve_and_record

    monkeypatch.setattr("manufacturing_scheduler.cpsat.cp_model.CpSolver", Spy)
    p = problem((machine("M"),), (job("A", (op("a", 1, "M"),)),))
    solve(p, SolverProfile(ProfileMode.BENCHMARK, 3.5, 2, 41))
    assert seen == {"time": 3.5, "workers": 2, "seed": 41}


# ---- properties: the checker and the oracle, not golden outputs


def _problems(tiny: bool) -> Any:
    sizes = (1, 2) if tiny else (1, 4)

    @st.composite
    def build(draw: Any) -> SchedulingProblem:
        horizon = draw(st.integers(5, 8) if tiny else st.integers(14, 40))
        count = draw(st.integers(1, 2 if tiny else 3))
        names = [f"M{i}" for i in range(count)]
        machines = []
        for name in names:
            windows: list[tuple[int, int]] = []
            if draw(st.integers(0, 2)) == 0:
                a = draw(st.integers(0, horizon - 2))
                windows.append((a, a + draw(st.integers(1, 2))))
            machines.append(machine(name, draw(st.integers(1, 2)), *windows))
        jobs = []
        for index in range(draw(st.integers(*sizes))):
            ops = tuple(
                op(
                    f"o{k}",
                    draw(st.integers(1, 3)),
                    *draw(
                        st.lists(
                            st.sampled_from(names),
                            unique=True,
                            min_size=0 if draw(st.integers(0, 24)) == 0 else 1,
                            max_size=count,
                        )
                    ),
                )
                for k in range(draw(st.integers(1, 2 if tiny else 3)))
            )
            jobs.append(
                job(
                    f"J{index}",
                    ops,
                    draw(st.integers(0, 2)),
                    draw(st.integers(0, horizon)),
                    draw(st.booleans()) and draw(st.booleans()),
                )
            )
        return SchedulingProblem("tick", horizon, tuple(machines), tuple(jobs))

    return build()


@settings(max_examples=60, deadline=None, derandomize=True)
@given(_problems(tiny=True))
def test_the_model_agrees_with_an_exhaustive_oracle_on_tiny_problems(
    p: SchedulingProblem,
) -> None:
    expected = brute_force(p)
    result = solve(p, PROFILE)
    if expected is None:
        assert result.status is SolveStatus.INFEASIBLE
        assert result.infeasibility_reason in InfeasibilityReason
    else:
        assert result.status is SolveStatus.OPTIMAL
        assert result.objective_ticks == expected == tardiness(p, result)
        assert violations(p, result) == []


@settings(max_examples=40, deadline=None, derandomize=True)
@given(_problems(tiny=False))
def test_every_returned_schedule_satisfies_every_hard_constraint(
    p: SchedulingProblem,
) -> None:
    result = solve(p, PROFILE)
    if result.status in (SolveStatus.OPTIMAL, SolveStatus.TIME_LIMIT_WITH_SOLUTION):
        assert violations(p, result) == []
        assert result.objective_ticks == tardiness(p, result)
        if result.status is SolveStatus.OPTIMAL:
            assert result.bound_ticks == result.objective_ticks
    else:
        assert result.placements == () and result.objective_ticks is None
        if result.status is SolveStatus.INFEASIBLE:
            assert result.infeasibility_reason is not None
    assert result.held_job_ids == tuple(j.job_id for j in p.jobs if j.held)


# ---- inputs are explicit and strictly typed


def loose(value: object) -> Any:
    """Hand a wrongly typed value to a strict constructor without a type suppression."""
    return value


INVALID: list[tuple[str, Any]] = [
    ("empty job id", lambda: job("", (op("a", 1, "M"),))),
    ("no operations", lambda: Job("J", (), 0, 1, False)),
    ("zero duration", lambda: op("a", 0, "M")),
    ("bool duration", lambda: Operation("a", True, ("M",))),
    ("float duration", lambda: Operation("a", loose(1.5), ("M",))),
    ("duplicate eligible", lambda: op("a", 1, "M", "M")),
    ("held not a bool", lambda: Job("J", (op("a", 1, "M"),), 0, 1, loose(1))),
    ("negative release", lambda: job("J", (op("a", 1, "M"),), release=-1)),
    ("zero capacity", lambda: Machine("M", 0, ())),
    ("empty window", lambda: Window(3, 3)),
    ("overlapping windows", lambda: machine("M", 1, (0, 4), (3, 6))),
    ("duplicate op ids", lambda: job("J", (op("a", 1, "M"), op("a", 1, "M")))),
    (
        "no machines",
        lambda: SchedulingProblem("t", 5, (), (job("J", (op("a", 1, "M"),)),)),
    ),
    (
        "zero horizon",
        lambda: problem((machine("M"),), (job("J", (op("a", 1, "M"),)),), horizon=0),
    ),
    (
        "unknown machine",
        lambda: problem((machine("M"),), (job("J", (op("a", 1, "X"),)),)),
    ),
    (
        "duplicate jobs",
        lambda: problem((machine("M"),), (job("J", (op("a", 1, "M"),)),) * 2),
    ),
    ("profile without a mode", lambda: SolverProfile(loose("OPERATIONAL"), 1.0, 1, 0)),
    ("profile zero budget", lambda: SolverProfile(ProfileMode.OPERATIONAL, 0, 1, 0)),
    (
        "profile nan budget",
        lambda: SolverProfile(ProfileMode.OPERATIONAL, float("nan"), 1, 0),
    ),
    ("profile bool budget", lambda: SolverProfile(ProfileMode.OPERATIONAL, True, 1, 0)),
    ("profile no workers", lambda: SolverProfile(ProfileMode.OPERATIONAL, 1.0, 0, 0)),
    (
        "profile negative seed",
        lambda: SolverProfile(ProfileMode.OPERATIONAL, 1.0, 1, -1),
    ),
]


@pytest.mark.parametrize(
    "factory", [c[1] for c in INVALID], ids=[c[0] for c in INVALID]
)
def test_a_malformed_input_is_rejected_not_defaulted(factory: Any) -> None:
    with pytest.raises(InvalidProblemError):
        factory()


def test_solve_refuses_anything_but_the_typed_inputs() -> None:
    with pytest.raises(InvalidProblemError):
        solve(loose({"jobs": []}), PROFILE)
    with pytest.raises(InvalidProblemError):
        solve(problem((machine("M"),), (job("J", (op("a", 1, "M"),)),)), loose(None))


# ---- the solver stays separate from the independent validator


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add((node.module or "").split(".")[0])
    return found


def test_the_solver_imports_only_the_standard_library_ortools_and_its_own_package() -> (
    None
):
    allowed = set(sys.stdlib_module_names) | {"ortools", "manufacturing_scheduler"}
    for name in ("cpsat.py", "cpsat_problem.py"):
        found = _imports(SRC / name)
        assert found <= allowed, (name, found - allowed)
        assert "schedule_validator" not in found
