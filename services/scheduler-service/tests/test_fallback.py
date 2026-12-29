"""Bounded fallback and explicit failure (FR-SCH-012; TEST-SCH-005-001).

The hard-constraint checker of the CP-SAT tests judges every heuristic candidate.
Synthetic problems and a stated clock; no NFR-PERF-008 measurement.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import manufacturing_scheduler.replanning as module
import pytest
from hypothesis import given
from hypothesis import strategies as st
from manufacturing_scheduler.cpsat import (
    Commitment,
    ProfileMode,
    SolveResult,
    SolverProfile,
    SolveStatus,
    solve,
)
from manufacturing_scheduler.cpsat_problem import (
    Job,
    Machine,
    Operation,
    SchedulingProblem,
    Window,
)
from manufacturing_scheduler.errors import InvalidProblemError, ReplanError
from manufacturing_scheduler.fallback import (
    FallbackReason,
    FallbackResult,
    FallbackStatus,
    heuristic_schedule,
)
from test_cpsat import job, machine, op, violations
from test_replanning import at, baseline, observe, policy
from test_replanning import job as lot

R = module.ReplanReason


def problem(
    jobs: tuple[Job, ...], machines: tuple[Machine, ...], horizon: int = 100
) -> SchedulingProblem:
    return SchedulingProblem("tick", horizon, machines, jobs)


def judged(stated: SchedulingProblem, found: FallbackResult) -> list[str]:
    as_solved = SolveResult(
        SolveStatus.TIME_LIMIT_WITH_SOLUTION,
        found.placements,
        None,
        None,
        None,
        None,
        found.held_job_ids,
        None,
        SolverProfile(ProfileMode.OPERATIONAL, 1.0, 1, 0),
    )
    return violations(stated, as_solved)


def spots(found: FallbackResult) -> dict[str, tuple[str, int]]:
    return {p.operation_id: (p.machine_id, p.start_tick) for p in found.placements}


ROUTE = st.lists(
    st.tuples(st.integers(1, 6), st.sampled_from(["M1", "M2", "M3"])),
    min_size=1,
    max_size=4,
)


@given(
    st.lists(
        st.tuples(ROUTE, st.integers(0, 9), st.booleans()), min_size=1, max_size=6
    ),
    st.integers(1, 3),
    st.lists(st.tuples(st.integers(0, 30), st.integers(1, 8)), max_size=1),
)
def test_every_candidate_is_feasible_and_ignores_input_order(
    drawn: list[tuple[list[tuple[int, str]], int, bool]],
    capacity: int,
    outages: list[tuple[int, int]],
) -> None:
    jobs = tuple(
        Job(
            f"J{n}",
            tuple(
                Operation(f"J{n}-{i}", ticks, tuple(dict.fromkeys((home, "M3"))))
                for i, (ticks, home) in enumerate(route)
            ),
            release,
            20,
            held,
        )
        for n, (route, release, held) in enumerate(drawn)
    )
    windows = tuple(Window(a, a + d) for a, d in outages)
    machines = tuple(Machine(f"M{m}", capacity, windows) for m in (1, 2, 3))
    stated = problem(jobs, machines, horizon=1_000)
    found = heuristic_schedule(stated)
    if all(j.held for j in jobs):
        assert found.reason is FallbackReason.HOLD_BLOCKING_PRODUCTION
        return
    assert found.status is FallbackStatus.CANDIDATE and judged(stated, found) == []
    shuffled = problem(jobs[::-1], machines[::-1], horizon=1_000)
    assert heuristic_schedule(shuffled).placements == found.placements


def test_lots_go_fifo_to_the_earliest_free_slot() -> None:
    jobs = (
        job("late", (op("late1", 5, "M1", "M2"),), release=1),
        job("A", (op("A1", 4, "M2"), op("A2", 3, "M1", "M2"))),
        job("B", (op("B1", 3, "M1"),)),
    )
    stated = problem(jobs, (machine("M1", 1, (3, 6)), machine("M2")))
    found = heuristic_schedule(stated)
    assert spots(found) == {
        "A1": ("M2", 0),
        "A2": ("M2", 4),  # M1 is down until 6
        "B1": ("M1", 0),
        "late1": ("M1", 6),
    }
    assert judged(stated, found) == []


@pytest.mark.parametrize(
    ("jobs", "machines", "reason"),
    [
        (
            (job("A", (op("A1", 1),)),),
            (machine("M1"),),
            FallbackReason.NO_ELIGIBLE_RESOURCE,
        ),
        (
            (job("A", (op("A1", 1, "M1"),), held=True),),
            (machine("M1"),),
            FallbackReason.HOLD_BLOCKING_PRODUCTION,
        ),
        (
            (job("A", (op("A1", 6, "M1"),)), job("B", (op("B1", 6, "M1"),))),
            (machine("M1"),),
            FallbackReason.NOT_PLACED_WITHIN_HORIZON,
        ),
        (
            (job("A", (op("A1", 6, "M1"),)),),
            (machine("M1", 1, (4, 8)),),
            FallbackReason.NOT_PLACED_WITHIN_HORIZON,
        ),
        (
            (job("A", (op("A1", 6, "M1"),), release=5),),
            (machine("M1"),),
            FallbackReason.NOT_PLACED_WITHIN_HORIZON,
        ),
        (
            (job("A", (op("A1", 6, "M1"), op("A2", 6, "M2"))),),
            (machine("M1"), machine("M2")),
            FallbackReason.NOT_PLACED_WITHIN_HORIZON,
        ),
    ],
    ids=["no-machine", "all-held", "full", "outage", "release", "route"],
)
def test_what_cannot_be_placed_is_an_explicit_failure_without_placements(
    jobs: tuple[Job, ...], machines: tuple[Machine, ...], reason: FallbackReason
) -> None:
    found = heuristic_schedule(problem(jobs, machines, horizon=10))
    assert found.status is FallbackStatus.NO_CANDIDATE and found.placements == ()
    assert found.reason is reason and found.subject_id is not None


def fixed(name: str, start: int, machine_id: str = "M1") -> Commitment:
    return Commitment(name[0], name, machine_id, start, True, 0, 0)


def test_fixed_work_keeps_its_slot_and_conflicting_fixed_work_fails() -> None:
    steps = (op("A1", 5, "M1"), op("A2", 5, "M1"))
    jobs = (job("A", steps, release=3), job("B", (op("B1", 4, "M1"),)))
    stated = problem(jobs, (machine("M1", 1, (20, 30)),))
    found = heuristic_schedule(stated, commitments=(fixed("A1", 0),))
    assert spots(found) == {"A1": ("M1", 0), "A2": ("M1", 9), "B1": ("M1", 5)}
    for commitments in (
        (fixed("A1", 0), fixed("B1", 2)),  # one slot
        (fixed("A1", 18),),  # inside the outage
        (fixed("A1", 6), fixed("A2", 0)),  # before its predecessor
        (fixed("A1", 96),),  # past the horizon
    ):
        failed = heuristic_schedule(stated, commitments=commitments)
        assert failed.reason is FallbackReason.FIXED_WORK_CONFLICT
    for malformed in (fixed("A1", 0, "M9"), fixed("Z1", 0), "A1"):
        with pytest.raises(InvalidProblemError):
            heuristic_schedule(stated, commitments=(malformed,))  # type: ignore[arg-type]


def test_the_heuristic_fills_the_stress_ceilings_and_nothing_larger_exists() -> None:
    machines = tuple(machine(f"M{m}") for m in range(100))
    jobs = tuple(
        job(f"J{n:03}", (op("o", 1, *(m.machine_id for m in machines)),))
        for n in range(250)
    )
    stated = problem(jobs, machines)
    found = heuristic_schedule(stated)
    assert len(found.placements) == 250 and judged(stated, found) == []
    with pytest.raises(InvalidProblemError, match="out of bounds"):
        problem((*jobs, job("extra", jobs[0].operations)), machines)
    with pytest.raises(InvalidProblemError, match="out of bounds"):
        problem(jobs, (*machines, machine("extra")))


# ---- one decision budget across attempts and fallback


def clocked(monkeypatch: pytest.MonkeyPatch, spent: list[float]) -> list[float | None]:
    """CP-SAT finds nothing; attempt ``n`` takes ``spent[n]`` seconds of a stated clock."""
    now = [0.0]
    deadlines: list[float | None] = []
    real = module.solve

    def nothing(stated: Any, profile: Any, **options: Any) -> SolveResult:
        deadlines.append(options["deadline"])
        now[0] += spent[len(deadlines) - 1]
        return replace(
            real(stated, profile, commitments=options["commitments"]),
            status=SolveStatus.FAILED,
            placements=(),
        )

    monkeypatch.setattr(module, "solve", nothing)
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return deadlines


def repairable(**changes: Any) -> module.ReplanResult:
    """One kept commitment and one new lot: local repair is tried before a full solve."""
    observation = observe((lot("A"), lot("B")))
    return module.replan(
        observation,
        baseline(at("A", "M1", 20)),
        (),
        policy(**changes),
        seconds_per_tick=60,  # fixture scale; a baseline comparison needs one
    )


def test_a_later_attempt_gets_the_same_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deadlines = clocked(monkeypatch, [4.0, 4.0])
    result = repairable()  # a 10 s policy
    assert deadlines == [9.0, 9.0] and result.decision_budget_seconds == 10.0
    assert result.action is module.ReplanAction.HEURISTIC_FALLBACK
    assert result.reasons[-2:] == (R.LOCAL_REPAIR_NO_SOLUTION, R.HEURISTIC_FALLBACK)


def test_a_spent_budget_skips_cp_sat_and_answers_with_the_heuristic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deadlines = clocked(monkeypatch, [9.5])
    result = repairable()
    assert len(deadlines) == 1
    assert result.reasons[-3:] == (
        R.LOCAL_REPAIR_NO_SOLUTION,
        R.BUDGET_EXHAUSTED,
        R.HEURISTIC_FALLBACK,
    )
    assert result.feasible
    assert result.action is module.ReplanAction.HEURISTIC_FALLBACK
    assert result.solve is not None and result.solve.status is SolveStatus.FAILED
    assert result.solve.placements == () and result.fallback is not None
    assert result.placements == result.fallback.placements != ()


@pytest.mark.parametrize(
    ("mode", "budget"),
    [(ProfileMode.OPERATIONAL, 30.0), (ProfileMode.BENCHMARK, 60.0)],
)
def test_only_an_operational_budget_is_capped_at_thirty_seconds(
    mode: ProfileMode, budget: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    deadlines = clocked(monkeypatch, [0.0, 0.0])
    result = repairable(solver=SolverProfile(mode, 60.0, 1, 7))
    assert result.decision_budget_seconds == budget
    assert deadlines == [budget * 0.9] * 2


def test_no_solution_and_no_room_is_an_explicit_no_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clocked(monkeypatch, [0.0])
    observation = observe((lot("A"), lot("B")), horizon=15)
    result = module.replan(observation, None, (), policy())
    assert not result.feasible and result.placements == () and result.stability is None
    assert result.action is module.ReplanAction.HEURISTIC_FALLBACK
    assert result.reasons[-1] is R.FALLBACK_NO_CANDIDATE
    with pytest.raises(ReplanError, match="NO_CANDIDATE"):
        result.as_baseline()


@pytest.mark.parametrize("solver_answers", [True, False], ids=["cp-sat", "heuristic"])
def test_steps_after_running_work_wait_for_the_release(
    solver_answers: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A1 has run since tick 0, but the lot's stated release is tick 50."""
    if not solver_answers:
        clocked(monkeypatch, [0.0])
    steps = (op("A1", 10, "M1"), op("A2", 5, "M1"), op("A3", 5, "M1"))
    observation = module.Observation(
        "w1",
        "r1",
        5,
        # Due at 0, so finishing as early as allowed is the only optimum.
        problem((job("A", steps, release=50, due=0),), (machine("M1"),)),
        (module.Progress("A", "A1", module.ProgressState.RUNNING, "M1", 0),),
    )
    result = module.replan(observation, None, (), policy())
    assert (result.fallback is None) is solver_answers
    starts = {p.operation_id: p.start_tick for p in result.placements}
    assert starts == {"A1": 0, "A2": 50, "A3": 55}


def test_a_direct_solve_keeps_its_profile_budget_and_a_passed_deadline_stops_it() -> (
    None
):
    stated = problem((job("A", (op("A1", 1, "M1"),)),), (machine("M1"),))
    profile = SolverProfile(ProfileMode.BENCHMARK, 60.0, 1, 7)
    assert solve(stated, profile).status is SolveStatus.OPTIMAL
    late = solve(stated, profile, deadline=0.0)
    assert late.status is SolveStatus.FAILED and late.placements == ()
    assert late.detail == "NO_SOLUTION_WITHIN_BUDGET" and late.profile == profile
