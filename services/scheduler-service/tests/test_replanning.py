"""Rolling-horizon and event-triggered rescheduling (FR-SCH-002/003; TEST-SCH-REPLAN).

Problems, baselines and typed triggers are synthetic development inputs. The snapshot
triggers use the published fixture, and one test takes its disruption from real
Simulator transitions. None of this is a live subscription, AV-SCEN-02, BENCH-SCH-001,
BENCH-RQ2-001 or integration acceptance.
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import manufacturing_scheduler.replanning as module
import pytest
from hypothesis import given
from hypothesis import strategies as st
from manufacturing_scheduler.cpsat import (
    Commitment,
    InfeasibilityReason,
    Placement,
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
from manufacturing_scheduler.replanning import (
    Baseline,
    Observation,
    Progress,
    ProgressState,
    ReplanAction,
    ReplanPolicy,
    ReplanReason,
    ReplanResult,
    Trigger,
    TriggerClass,
    run_rolling_horizon,
    snapshot_triggers,
)
from manufacturing_scheduler.snapshot import FreshnessPolicy, parse_snapshot
from test_cpsat import violations

A = ReplanAction
R = ReplanReason
T = TriggerClass
P = ProgressState
SOLVER = SolverProfile(ProfileMode.OPERATIONAL, 10.0, 1, 7)
#: A fixture tick length. The code under test has no default: every test states it.
SECONDS_PER_TICK = 60


def replan(
    observation: Observation,
    plan: Baseline | None,
    triggers: tuple[Trigger, ...],
    rule: ReplanPolicy,
) -> ReplanResult:
    """``module.replan`` with this module's explicit fixture tick length."""
    return module.replan(
        observation, plan, triggers, rule, seconds_per_tick=SECONDS_PER_TICK
    )


FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "manufacturing-core/contracts/v1/scheduling-snapshot.normal.json"
)


def policy(**changes: Any) -> ReplanPolicy:
    base: dict[str, Any] = {
        "policy_id": "dev-replan",
        "version": "0.1",
        "window_ticks": 100,
        "cadence_ticks": 1_000,
        "freeze_ticks": 0,
        "freeze_weight": 0,
        "tardiness_weight": 10,
        "shift_weight": 1,
        "machine_change_weight": 5,
        "accepted": frozenset(T),
        "solver": SOLVER,
    }
    return ReplanPolicy(**(base | changes))


def job(
    name: str,
    duration: int = 10,
    machines: tuple[str, ...] = ("M1",),
    *,
    release: int = 0,
    due: int = 100,
    held: bool = False,
) -> Job:
    step = Operation(f"{name}1", duration, machines)
    return Job(name, (step,), release, due, held)


def machine(name: str, *windows: tuple[int, int], capacity: int = 1) -> Machine:
    return Machine(name, capacity, tuple(Window(a, b) for a, b in windows))


def facts(
    jobs: tuple[Job, ...],
    running: tuple[Placement, ...] = (),
    interrupted: tuple[Placement, ...] = (),
) -> tuple[Progress, ...]:
    """One explicit fact per job; anything not listed has not started."""
    started = {
        item.job_id: Progress(
            item.job_id, item.operation_id, state, item.machine_id, item.start_tick
        )
        for state, items in ((P.RUNNING, running), (P.INTERRUPTED, interrupted))
        for item in items
    }
    return tuple(
        started.get(j.job_id)
        or Progress(j.job_id, j.operations[0].operation_id, P.NOT_STARTED)
        for j in jobs
    )


def observe(
    jobs: tuple[Job, ...],
    machines: tuple[Machine, ...] = (machine("M1"),),
    *,
    now: int = 0,
    revision: str = "r1",
    horizon: int = 200,
    running: tuple[Placement, ...] = (),
    interrupted: tuple[Placement, ...] = (),
) -> Observation:
    problem = SchedulingProblem("tick", horizon, machines, jobs)
    progress = facts(jobs, running, interrupted)
    return Observation("w1", revision, now, problem, progress)


def at(name: str, machine_id: str, start: int, duration: int = 10) -> Placement:
    return Placement(name, f"{name}1", machine_id, start, start + duration)


def baseline(*placements: Placement, planned: int = 0) -> Baseline:
    return Baseline("w1", "r0", planned, planned, placements)


def event(
    kind: TriggerClass, subject: str | None, tick: int = 0, name: str = "e1"
) -> Trigger:
    return Trigger(name, kind, "w1", subject, tick)


def spots(result: ReplanResult) -> dict[str, tuple[str, int]]:
    return {p.job_id: (p.machine_id, p.start_tick) for p in result.placements}


def checked(result: ReplanResult, observation: Observation) -> ReplanResult:
    """The separate hard-constraint checker of the CP-SAT tests agrees."""
    assert result.feasible
    if result.solve is not None:
        solved = replace(result.solve, held_job_ids=result.held_job_ids)
        assert violations(observation.problem, solved) == []
    return result


TWO = (machine("M1"), machine("M2"))
PAIR = (job("A", machines=("M1", "M2")), job("B", machines=("M1", "M2")))


def checked_partial(result: ReplanResult) -> ReplanResult:
    assert result.feasible and result.solve is not None
    return result


# ---- the rolling loop and cadence


def test_without_a_baseline_the_first_plan_is_a_full_schedule() -> None:
    tight = tuple(job(n, machines=("M1", "M2"), due=10) for n in "AB")
    observation = observe(tight, TWO)
    result = checked(replan(observation, None, (), policy()), observation)
    assert result.action is A.FULL_RESCHEDULE and result.reasons == (R.NO_BASELINE,)
    assert {m for m, _ in spots(result).values()} == {"M1", "M2"}
    assert result.stability is None and result.profile_status == "DEVELOPMENT_UNFROZEN"
    assert result.as_baseline().placements == result.placements


def test_cadence_is_measured_from_the_last_solve_not_the_last_look() -> None:
    plan = baseline(at("A", "M1", 100), at("B", "M1", 120))
    jobs = (job("A", due=200), job("B", due=200))
    rule = policy(cadence_ticks=50)
    early = replan(observe(jobs, now=49), plan, (), rule)
    assert early.action is A.NO_ACTION and early.reasons == (R.NOTHING_CHANGED,)
    assert early.placements == plan.placements and early.planned_at_tick == 0
    due = replan(observe(jobs, now=50), early.as_baseline(), (), rule)
    assert due.action is A.FULL_RESCHEDULE and due.reasons == (R.CADENCE_DUE,)
    assert due.planned_at_tick == 50


def test_only_an_adopted_candidate_becomes_the_next_baseline() -> None:
    jobs = (job("A"), job("B"))
    steps = [(observe(jobs, now=n, revision=f"r{n}"), ()) for n in (0, 0)]
    taken = run_rolling_horizon(
        steps, policy(), adopt=lambda r: True, seconds_per_tick=SECONDS_PER_TICK
    )
    assert [r.action for r in taken] == [A.FULL_RESCHEDULE, A.NO_ACTION]
    refused = run_rolling_horizon(
        steps, policy(), adopt=lambda r: False, seconds_per_tick=SECONDS_PER_TICK
    )
    assert [r.action for r in refused] == [A.FULL_RESCHEDULE, A.FULL_RESCHEDULE]


def test_work_outside_the_window_is_deferred_and_admitted_later() -> None:
    jobs = (job("A"), job("late", release=150, due=300))
    rule = policy(window_ticks=100)
    first = replan(observe(jobs, horizon=400), None, (), rule)
    assert first.deferred_job_ids == ("late",) and set(spots(first)) == {"A"}
    # A has finished, so it is no longer remaining work.
    later = observe(jobs[1:], now=60, revision="r2", horizon=400)
    result = checked(replan(later, first.as_baseline(), (), rule), later)
    assert result.reasons == (R.NEW_WORK,) and result.action is A.FULL_RESCHEDULE
    assert spots(result)["late"] == ("M1", 150) and not result.deferred_job_ids


# ---- disruptions


def failure_case() -> tuple[Observation, Baseline]:
    plan = baseline(
        at("A", "M1", 0), at("B", "M2", 0), at("C", "M1", 10), at("D", "M2", 10)
    )
    jobs = tuple(job(n, machines=("M1", "M2")) for n in "ABCD")
    down = (machine("M1", (2, 60)), machine("M2"))
    return observe(jobs, down, now=2, running=(at("B", "M2", 0),)), plan


def test_a_machine_failure_repairs_locally_and_keeps_unaffected_commitments() -> None:
    observation, plan = failure_case()
    failed = event(T.MACHINE_FAILED, "M1", 2)
    result = checked(replan(observation, plan, (failed,), policy()), observation)
    assert result.action is A.LOCAL_REPAIR
    assert result.reasons == (R.INVALID_COMMITMENT,)
    assert result.released == (("A", "A1"), ("C", "C1"))
    assert result.running == (("B", "B1"),)
    after = spots(result)
    assert after["B"] == ("M2", 0) and after["D"] == ("M2", 10)
    assert {after["A"][0], after["C"][0]} == {"M2"}
    assert min(after["A"][1], after["C"][1]) >= 20
    # M1 lost A and C; M2 gained them (AnalysisPackage membership semantics).
    assert result.stability is not None
    assert result.stability.changed_machine_count == 2


def test_a_failure_overrides_the_freeze_window() -> None:
    observation, plan = failure_case()
    frozen = policy(freeze_ticks=100, freeze_weight=100)
    result = checked(replan(observation, plan, (), frozen), observation)
    assert all(m == "M2" for m, _ in spots(result).values())


def test_a_changed_state_is_acted_on_even_without_its_event() -> None:
    observation, plan = failure_case()
    result = replan(observation, plan, (), policy())
    assert result.action is A.LOCAL_REPAIR and R.INVALID_COMMITMENT in result.reasons


@pytest.mark.parametrize(
    ("kind", "subject"),
    [(T.MACHINE_FAILED, "M1"), (T.MATERIAL_HELD, "A")],
)
def test_an_event_the_stated_problem_contradicts_is_refused(
    kind: TriggerClass, subject: str
) -> None:
    observation = observe((job("A"),), now=2)
    with pytest.raises(ReplanError, match="STATE_CONTRADICTS_EVENT"):
        replan(
            observation,
            baseline(at("A", "M1", 5)),
            (event(kind, subject, 2),),
            policy(),
        )


def test_a_hold_drops_future_commitments_and_keeps_the_rest() -> None:
    jobs = (job("A", held=True), job("B"))
    plan = baseline(at("A", "M1", 20), at("B", "M1", 40))
    held = event(T.MATERIAL_HELD, "A", 1)
    result = replan(observe(jobs, now=1), plan, (held,), policy())
    assert result.action is A.LOCAL_REPAIR and result.held_job_ids == ("A",)
    assert result.released == (("A", "A1"),) and spots(result) == {"B": ("M1", 40)}


def test_a_planned_start_that_never_happened_is_rescheduled_not_pinned() -> None:
    observation = observe((job("A"),), now=5)
    result = replan(observation, baseline(at("A", "M1", 0)), (), policy())
    assert result.released == (("A", "A1"),) and result.running == ()
    assert spots(result) == {"A": ("M1", 5)}


def fact(
    job_id: str = "A",
    state: ProgressState = ProgressState.RUNNING,
    machine_id: str = "M2",
    start: int = 0,
    operation: str | None = None,
) -> Progress:
    return Progress(job_id, operation or f"{job_id}1", state, machine_id, start)


@pytest.mark.parametrize(
    ("progress", "now", "horizon", "code"),
    [
        ((fact(machine_id="M1"),), 5, 200, "PROGRESS_CONTRADICTS_STATE"),
        ((fact(start=9),), 5, 200, "PROGRESS_CONTRADICTS_STATE"),
        ((fact(),), 15, 200, "PROGRESS_CONTRADICTS_STATE"),
        ((fact(),), 5, 8, "PROGRESS_CONTRADICTS_STATE"),
        ((fact(machine_id="M9"),), 5, 200, "PROGRESS_CONTRADICTS_STATE"),
        ((fact(operation="A2"),), 5, 200, "PROGRESS_CONTRADICTS_STATE"),
        ((fact("B"),), 5, 200, "PROGRESS_INCOMPLETE"),
        ((fact(), fact()), 5, 200, "PROGRESS_INCOMPLETE"),
        ((), 5, 200, "PROGRESS_INCOMPLETE"),
    ],
    ids=[
        "machine-down",
        "future-start",
        "overrun",
        "beyond-horizon",
        "unknown-machine",
        "not-the-next-step",
        "unknown-job",
        "twice",
        "missing",
    ],
)
def test_progress_that_contradicts_or_omits_the_state_is_refused(
    progress: tuple[Progress, ...], now: int, horizon: int, code: str
) -> None:
    down = (machine("M1", (2, 60)), machine("M2"))
    jobs = (job("A", machines=("M1", "M2")),)
    problem = SchedulingProblem("tick", horizon, down, jobs)
    with pytest.raises(ReplanError, match=code):
        Observation("w1", "r1", now, problem, progress)


@pytest.mark.parametrize(
    "values",
    [
        ("A", "A1", "RUNNING", "M1", 0),
        ("A", "A1", P.RUNNING, None, 0),
        ("A", "A1", P.RUNNING, "M1", None),
        ("A", "A1", P.RUNNING, "M1", True),
        ("A", "A1", P.INTERRUPTED, "M1", -1),
        ("A", "A1", P.NOT_STARTED, "M1", 0),
    ],
)
def test_a_malformed_progress_fact_is_refused(values: tuple[Any, ...]) -> None:
    with pytest.raises(ReplanError, match="MALFORMED"):
        Progress(*values)


@pytest.mark.parametrize(
    "placements",
    [
        [at("A", "M1", 0)],
        ("not a placement",),
        (Placement("A", "A1", "M1", True, 10),),
        (Placement("A", "A1", "M1", -1, 9),),
        (Placement("A", "A1", "M1", 10, 10),),
        (Placement("A", "A1", " ", 0, 10),),
    ],
    ids=["list", "type", "bool", "negative", "reversed", "blank"],
)
def test_a_malformed_baseline_is_refused(placements: Any) -> None:
    with pytest.raises(ReplanError, match="MALFORMED"):
        Baseline("w1", "r0", 0, 0, placements)


@pytest.mark.parametrize("second", [P.RUNNING, P.INTERRUPTED])
def test_more_occupancy_than_capacity_is_never_reported_feasible(
    second: ProgressState,
) -> None:
    jobs = (job("A"), job("B"))
    progress = (fact(machine_id="M1"), fact("B", second, "M1"))
    problem = SchedulingProblem("tick", 200, (machine("M1"),), jobs)
    with pytest.raises(ReplanError, match="OCCUPANCY_EXCEEDS_CAPACITY"):
        Observation("w1", "r1", 5, problem, progress)


def test_two_running_operations_fit_a_capacity_of_two() -> None:
    both = (at("A", "M1", 0), at("B", "M1", 0))
    twice = (machine("M1", capacity=2),)
    observation = observe((job("A"), job("B")), twice, now=5, running=both)
    result = replan(observation, baseline(*both), (), policy())
    assert result.feasible and result.action is A.NO_ACTION
    assert result.placements == both


# ---- interrupted work


def paused_case(
    *others: Job, capacity: int = 1, down: tuple[int, int] | None = (6, 45)
) -> tuple[Observation, Baseline]:
    """A started on M1 at 0, was paused, and has B waiting behind it."""
    jobs = (job("A", 20, ("M1", "M2")), *others)
    windows = (down,) if down else ()
    machines = (machine("M1", *windows, capacity=capacity), machine("M2"))
    observation = observe(jobs, machines, now=6, interrupted=(at("A", "M1", 0, 20),))
    return observation, baseline(at("A", "M1", 0, 20), at("B", "M1", 20))


@pytest.mark.parametrize("down", [(6, 45), None], ids=["paused", "resumed"])
def test_interrupted_work_is_blocked_and_never_started_again(
    down: tuple[int, int] | None,
) -> None:
    observation, plan = paused_case(job("B", machines=("M1", "M2")), down=down)
    result = replan(observation, plan, (), policy())
    assert result.feasible and not result.scope_complete
    assert result.blocked_job_ids == ("A",) and ("A", "A1") in result.released
    assert R.BLOCKED_BY_INTERRUPTED_WORK in result.reasons
    # M1 holds A for an unknown time, so B moves off it and keeps its start.
    assert spots(result) == {"B": ("M2", 20)}
    again = replan(observation, result.as_baseline(), (), policy())
    assert again.blocked_job_ids == ("A",) and set(spots(again)) == {"B"}


def test_a_paused_slot_leaves_the_rest_of_the_capacity_usable() -> None:
    observation, plan = paused_case(job("B"), capacity=2, down=None)
    result = replan(observation, plan, (), policy())
    assert result.blocked_job_ids == ("A",) and spots(result) == {"B": ("M1", 20)}


def test_a_paused_job_takes_one_of_two_slots_from_new_work() -> None:
    jobs = (job("A", 20), job("B"), job("C"))
    twice = (machine("M1", capacity=2),)
    observation = observe(jobs, twice, now=6, interrupted=(at("A", "M1", 0, 20),))
    result = replan(observation, None, (), policy())
    assert sorted(start for _, start in spots(result).values()) == [6, 16]


def test_work_that_only_the_blocked_machine_can_do_is_blocked_too() -> None:
    observation, plan = paused_case(job("B"), job("C", machines=("M2",)))
    result = replan(observation, plan, (), policy())
    assert result.blocked_job_ids == ("A", "B") and set(spots(result)) == {"C"}
    assert not result.scope_complete


def test_running_work_is_kept_when_its_other_machine_is_fully_paused() -> None:
    jobs = (job("P"), job("H", machines=("M1", "M2"), held=True))
    observation = observe(
        jobs,
        TWO,
        now=4,
        running=(at("H", "M2", 0),),
        interrupted=(at("P", "M1", 0),),
    )
    result = replan(observation, None, (), policy())
    assert result.feasible and result.blocked_job_ids == ("P",)
    assert spots(result) == {"H": ("M2", 0)}


def test_when_paused_work_holds_every_machine_everything_is_blocked() -> None:
    jobs = (job("P"), job("N", machines=()))
    observation = observe(jobs, now=4, interrupted=(at("P", "M1", 0),))
    result = replan(observation, None, (), policy())
    assert not result.feasible and result.blocked_job_ids == ("N", "P")


def test_with_only_interrupted_work_there_is_no_candidate_to_adopt() -> None:
    observation, plan = paused_case()
    result = replan(observation, plan, (), policy())
    assert not result.feasible and result.placements == ()
    with pytest.raises(ReplanError, match="NO_CANDIDATE"):
        result.as_baseline()


def test_a_held_interrupted_job_is_reported_both_ways_and_not_planned() -> None:
    jobs = (job("A", held=True), job("B", machines=("M2",)))
    machines = (machine("M1"), machine("M2"))
    observation = observe(jobs, machines, now=4, interrupted=(at("A", "M1", 0),))
    result = replan(observation, None, (), policy())
    assert result.held_job_ids == ("A",) == result.blocked_job_ids
    assert set(spots(result)) == {"B"}


# ---- the hard horizon holds for fixed work


def fixed(operation: str, start: int, job_id: str = "A") -> Commitment:
    return Commitment(job_id, operation, "M1", start, True, 0, 0)


def two_steps(release: int = 0, horizon: int = 20) -> SchedulingProblem:
    steps = (Operation("A1", 10, ("M1",)), Operation("A2", 5, ("M1",)))
    return SchedulingProblem(
        "tick", horizon, (machine("M1"),), (Job("A", steps, release, 20, False),)
    )


@pytest.mark.parametrize(
    "commitments",
    [
        (fixed("A1", 50),),
        (fixed("A1", 15),),
        (fixed("A1", 0), fixed("A2", 16)),
        (fixed("A1", 0), fixed("A2", 5)),
        (fixed("A1", 11),),
    ],
    ids=["start-past", "end-past", "second-step-past", "precedence", "no-room-after"],
)
def test_fixed_work_cannot_break_the_horizon_or_the_route(
    commitments: tuple[Commitment, ...],
) -> None:
    result = solve(two_steps(), SOLVER, commitments=commitments)
    assert result.status is SolveStatus.INFEASIBLE and result.placements == ()


@pytest.mark.parametrize("start", [11, 20, 50])
def test_a_single_fixed_operation_cannot_end_past_the_horizon(start: int) -> None:
    problem = observe((job("A"),), horizon=20).problem
    result = solve(problem, SOLVER, commitments=(fixed("A1", start),))
    assert result.status is SolveStatus.INFEASIBLE and result.placements == ()
    assert result.infeasibility_reason is (
        InfeasibilityReason.MANDATORY_CONSTRAINT_CONFLICT
    )
    assert result.subject_id == "A1"


def test_fixed_work_inside_the_horizon_stays_even_before_its_release() -> None:
    result = solve(
        two_steps(release=5), SOLVER, commitments=(fixed("A1", 0), fixed("A2", 15))
    )
    assert result.status is SolveStatus.OPTIMAL
    assert [(p.start_tick, p.end_tick) for p in result.placements] == [
        (0, 10),
        (15, 20),
    ]


def test_running_work_of_a_held_job_still_occupies_its_machine() -> None:
    jobs = (job("A", held=True), job("new", release=1))
    observation = observe(jobs, now=2, running=(at("A", "M1", 0),))
    result = replan(observation, baseline(at("A", "M1", 0)), (), policy())
    assert spots(result) == {"A": ("M1", 0), "new": ("M1", 10)}
    assert result.running == (("A", "A1"),)


def test_an_outage_that_is_over_does_not_disturb_running_work() -> None:
    jobs = (job("A"), job("new", release=5))
    recovered = (machine("M1", (1, 3)),)
    observation = observe(jobs, recovered, now=5, running=(at("A", "M1", 0),))
    result = replan(observation, baseline(at("A", "M1", 0)), (), policy())
    assert result.feasible and spots(result) == {"A": ("M1", 0), "new": ("M1", 10)}


def test_running_work_is_never_moved_by_a_full_reschedule() -> None:
    jobs = (job("A", due=100), job("urgent", release=0, due=10))
    plan = baseline(at("A", "M1", 0), at("urgent", "M1", 10))
    invalid = event(T.SCHEDULE_INVALIDATED, None, 3)
    observation = observe(jobs, now=3, running=(at("A", "M1", 0),))
    result = replan(observation, plan, (invalid,), policy())
    assert result.action is A.FULL_RESCHEDULE
    assert R.SCHEDULE_INVALIDATED in result.reasons
    assert spots(result) == {"A": ("M1", 0), "urgent": ("M1", 10)}


def test_a_quality_excursion_releases_that_jobs_unstarted_commitments() -> None:
    jobs = (job("A"), job("B"))
    plan = baseline(at("A", "M1", 20), at("B", "M1", 40))
    excursion = event(T.QUALITY_EXCURSION, "A", 1)
    result = replan(observe(jobs, now=1), plan, (excursion,), policy())
    assert result.action is A.LOCAL_REPAIR and result.reasons == (R.EXCURSION_RELEASE,)
    assert result.released == (("A", "A1"),) and spots(result)["B"] == ("M1", 40)


def test_reduced_capacity_releases_what_no_longer_fits() -> None:
    jobs = (job("A"), job("B"))
    plan = baseline(at("A", "M1", 20), at("B", "M1", 20))
    observation = observe(jobs, now=1)
    result = checked(replan(observation, plan, (), policy()), observation)
    assert R.INVALID_COMMITMENT in result.reasons
    assert sorted(start for _, start in spots(result).values()) in ([10, 20], [20, 30])


@pytest.mark.parametrize(
    ("kind", "action"),
    [
        (T.MACHINE_RECOVERED, A.FULL_RESCHEDULE),
        (T.PRIORITY_CHANGED, A.FULL_RESCHEDULE),
        (T.ELIGIBILITY_CHANGED, A.FULL_RESCHEDULE),
        (T.SCHEDULE_INVALIDATED, A.FULL_RESCHEDULE),
        (T.MAINTENANCE_CHANGED, A.NO_ACTION),
        (T.QUALITY_EXCURSION, A.NO_ACTION),
    ],
)
def test_each_accepted_class_resolves_to_a_stated_action(
    kind: TriggerClass, action: ReplanAction
) -> None:
    observation = observe((job("A"),), now=1)
    subject = None if kind is T.SCHEDULE_INVALIDATED else "other"
    result = replan(
        observation, baseline(at("A", "M1", 20)), (event(kind, subject, 1),), policy()
    )
    assert result.action is action and result.handled_event_ids == {"e1"}


# ---- local repair, fallback and explicit failure


def fallback_case(horizon: int = 30) -> tuple[Observation, Baseline]:
    jobs = (job("A", due=200), job("B", 15, due=200))
    return observe(jobs, horizon=horizon), baseline(at("A", "M1", 10))


def test_an_infeasible_local_repair_falls_back_to_a_full_reschedule() -> None:
    observation, plan = fallback_case()
    result = checked(replan(observation, plan, (), policy()), observation)
    assert result.action is A.FULL_RESCHEDULE
    assert result.reasons == (R.NEW_WORK, R.LOCAL_REPAIR_INFEASIBLE)
    assert spots(result) == {"B": ("M1", 0), "A": ("M1", 15)}


def test_an_infeasible_full_reschedule_is_explicit_and_cannot_be_adopted() -> None:
    observation, plan = fallback_case(horizon=20)
    result = replan(observation, plan, (), policy())
    assert not result.feasible and result.placements == () and result.stability is None
    assert result.solve is not None and result.solve.status is SolveStatus.INFEASIBLE
    assert result.solve.infeasibility_reason is (
        InfeasibilityReason.MANDATORY_CONSTRAINT_CONFLICT
    )
    with pytest.raises(ReplanError, match="NO_CANDIDATE"):
        result.as_baseline()


@pytest.mark.parametrize("failures", [1, 2], ids=["local-only", "both"])
def test_an_exhausted_solve_budget_is_explicit(
    failures: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    real = module.solve

    def budget(problem: Any, profile: Any, **options: Any) -> SolveResult:
        calls.append(1)
        found = real(problem, profile, **options)
        if len(calls) > failures:
            return found
        return replace(found, status=SolveStatus.FAILED, placements=())

    monkeypatch.setattr(module, "solve", budget)
    observation = observe((job("A"), job("B")))
    result = replan(observation, baseline(at("A", "M1", 20)), (), policy())
    assert len(calls) == 2
    assert result.action is (
        A.FULL_RESCHEDULE if failures == 1 else A.HEURISTIC_FALLBACK
    )
    assert R.LOCAL_REPAIR_NO_SOLUTION in result.reasons
    # With both attempts empty the heuristic fallback answers (WP-SCH-005); its
    # explicit no-plan path is in test_fallback.py.
    assert result.feasible
    assert (R.HEURISTIC_FALLBACK in result.reasons) is (failures == 2)


# ---- stability


def reorder(**weights: Any) -> ReplanResult:
    jobs = (job("A", due=100), job("B", due=10))
    plan = baseline(at("A", "M1", 0), at("B", "M1", 10))
    changed = event(T.PRIORITY_CHANGED, "B")
    return replan(observe(jobs), plan, (changed,), policy(**weights))


def test_stability_weight_changes_which_schedule_is_chosen() -> None:
    kept = reorder(tardiness_weight=1)  # 10 late costs less than 20 ticks of shift
    swapped = reorder(tardiness_weight=3)
    assert spots(kept) == {"A": ("M1", 0), "B": ("M1", 10)}
    assert spots(swapped) == {"A": ("M1", 10), "B": ("M1", 0)}
    assert kept.stability is not None and swapped.stability is not None
    assert kept.stability.assignment_changes == 0
    assert kept.stability.sequence_pair_disruption == Decimal(0)
    assert kept.stability.start_shift_median_seconds == Decimal(0)
    # Package semantics: both operations stay on M1, so no assignment or machine
    # changes and 0 % changed; the order of the one comparable pair reverses; each
    # start moves 10 ticks = 600 s.
    assert (
        swapped.stability.comparable_operation_count,
        swapped.stability.assignment_changes,
        swapped.stability.changed_machine_count,
        swapped.stability.sequence_pair_disruption,
        swapped.stability.start_shift_median_seconds,
        swapped.stability.changed_assignment_percentage,
    ) == (2, 0, 0, Decimal(1), Decimal(10 * SECONDS_PER_TICK), Decimal(0))


def test_the_freeze_window_makes_a_move_dearer_without_forbidding_it() -> None:
    soft = reorder(tardiness_weight=3, freeze_ticks=50, freeze_weight=1)
    assert spots(soft)["B"] == ("M1", 10)
    strong = reorder(tardiness_weight=30, freeze_ticks=50, freeze_weight=1)
    assert spots(strong)["B"] == ("M1", 0)


def test_an_equal_choice_stays_on_the_committed_machine() -> None:
    for committed in ("M1", "M2"):
        observation = observe((job("A", machines=("M1", "M2")),), TWO)
        recovered = event(T.MACHINE_RECOVERED, "M1")
        result = replan(
            observation, baseline(at("A", committed, 0)), (recovered,), policy()
        )
        assert spots(result) == {"A": (committed, 0)}


STEPS = st.lists(
    st.tuples(st.integers(1, 6), st.sampled_from(["M1", "M2"])), min_size=1, max_size=3
)


@given(st.lists(STEPS, min_size=1, max_size=4), st.integers(1, 12), st.booleans())
def test_every_candidate_after_a_failure_satisfies_the_hard_constraints(
    routes: list[list[tuple[int, str]]], now: int, held: bool
) -> None:
    jobs = tuple(
        Job(
            f"J{n}",
            tuple(
                Operation(f"J{n}-{i}", ticks, (home, "M3"))
                for i, (ticks, home) in enumerate(steps)
            ),
            0,
            20,
            False,
        )
        for n, steps in enumerate(routes)
    )
    machines = (machine("M1"), machine("M2"), machine("M3"))
    first = replan(observe(jobs, machines), None, (), policy())
    done = {(p.job_id, p.operation_id) for p in first.placements if p.end_tick <= now}
    left = []
    for index, item in enumerate(jobs):
        steps = tuple(
            o for o in item.operations if (item.job_id, o.operation_id) not in done
        )
        if steps:
            left.append(replace(item, operations=steps, held=held and index == 0))
    if not left:
        return
    down = (machine("M1", (now, now + 30)), machines[1], machines[2])
    open_steps = {(j.job_id, j.operations[0].operation_id) for j in left}
    started = tuple(
        p
        for p in first.placements
        if p.start_tick < now < p.end_tick and (p.job_id, p.operation_id) in open_steps
    )
    interrupted = tuple(p for p in started if p.machine_id == "M1")
    running = tuple(p for p in started if p.machine_id != "M1")
    observation = observe(
        tuple(left), down, now=now, running=running, interrupted=interrupted
    )
    result = replan(observation, first.as_baseline(), (), policy())
    assert result.feasible or result.blocked_job_ids
    before = {(p.job_id, p.operation_id): p for p in first.placements}
    after = {(p.job_id, p.operation_id): p for p in result.placements}
    for item in interrupted:
        assert (item.job_id, item.operation_id) not in after
    for key, item in after.items():
        assert item.machine_id != "M1" or item.start_tick >= now + 30
        assert not interrupted or item.machine_id != "M1"
        if item.start_tick < now:  # only work already running starts in the past
            assert item == before[key]
    if result.action is A.LOCAL_REPAIR:
        for key, item in after.items():
            if key not in result.released and key in before:
                assert item == before[key]
    if result.solve is not None and result.feasible and not result.held_job_ids:
        planned = tuple(
            replace(
                j,
                release_tick=0,
                operations=j.operations[:1]
                if j.job_id in result.blocked_job_ids
                else j.operations,
            )
            for j in observation.problem.jobs
            if j.job_id not in result.blocked_job_ids
            or any(p.job_id == j.job_id for p in running)
        )
        if planned:
            clamped = replace(observation.problem, jobs=planned)
            assert violations(clamped, result.solve) == []


# ---- events and inputs


def test_a_handled_or_repeated_event_is_reported_once() -> None:
    observation = observe((job("A"),), now=1)
    recovered = event(T.MACHINE_RECOVERED, "M1", 1)
    first = replan(
        observation, baseline(at("A", "M1", 20)), (recovered, recovered), policy()
    )
    assert first.duplicate_event_ids == ("e1",)
    again = replan(observation, first.as_baseline(), (recovered,), policy())
    assert again.action is A.NO_ACTION and again.duplicate_event_ids == ("e1",)


def test_a_late_event_is_listed_and_the_current_state_still_decides() -> None:
    observation = observe((job("A"),), now=30)
    late = event(T.MACHINE_FAILED, "M1", 2)
    plan = baseline(at("A", "M1", 40), planned=10)
    result = replan(observation, plan, (late,), policy())
    assert result.late_event_ids == ("e1",) and result.action is A.NO_ACTION


def test_an_unaccepted_class_is_reported_and_triggers_nothing() -> None:
    accepted = frozenset(T) - {T.PRIORITY_CHANGED}
    result = replan(
        observe((job("A"),)),
        baseline(at("A", "M1", 20)),
        (event(T.PRIORITY_CHANGED, "A"),),
        policy(accepted=accepted),
    )
    assert result.action is A.NO_ACTION and result.unaccepted_event_ids == ("e1",)


@pytest.mark.parametrize(
    ("observation", "plan", "triggers", "code"),
    [
        (
            observe((job("A"),)),
            None,
            (Trigger("e1", T.PRIORITY_CHANGED, "w2", "A", 0),),
            "CROSS_WORLD",
        ),
        (observe((job("A"),)), Baseline("w2", "r0", 0, 0, ()), (), "CROSS_WORLD"),
        (
            observe((job("A"),)),
            None,
            (event(T.PRIORITY_CHANGED, "A", 9),),
            "FUTURE_EVENT",
        ),
        (
            observe((job("A"),)),
            None,
            (event(T.PRIORITY_CHANGED, "A"), event(T.PRIORITY_CHANGED, "B")),
            "CONFLICTING_EVENT",
        ),
        (observe((job("A"),), now=4), baseline(planned=5), (), "STALE_OBSERVATION"),
        (observe((job("A"),)), None, ("not a trigger",), "MALFORMED"),
    ],
    ids=["event-world", "plan-world", "future", "conflict", "stale", "malformed"],
)
def test_inconsistent_inputs_are_refused(
    observation: Observation, plan: Baseline | None, triggers: Any, code: str
) -> None:
    with pytest.raises(ReplanError, match=code):
        replan(observation, plan, triggers, policy())


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"accepted": frozenset(T) - {T.MACHINE_FAILED}}, "SAFETY_TRIGGER"),
        ({"accepted": frozenset(T) - {T.MATERIAL_HELD}}, "SAFETY_TRIGGER"),
        ({"shift_weight": 0}, "shift_weight"),
        ({"machine_change_weight": 0}, "machine_change_weight"),
        ({"cadence_ticks": 0}, "cadence_ticks"),
        ({"accepted": {T.MACHINE_FAILED}}, "accepted"),
    ],
)
def test_a_policy_cannot_silence_safety_or_free_stability(
    changes: dict[str, Any], code: str
) -> None:
    with pytest.raises(ReplanError, match=code):
        policy(**changes)


def test_an_unknown_trigger_class_is_refused() -> None:
    with pytest.raises(ReplanError, match="UNKNOWN_TRIGGER"):
        Trigger("e1", "TOOL_BROKE", "w1", "M1", 0)  # pyright: ignore


def test_replanning_is_deterministic_and_leaves_its_inputs_alone() -> None:
    observation, plan = failure_case()
    before = copy.deepcopy((observation, plan))
    failed = (event(T.MACHINE_FAILED, "M1", 2),)
    first = replan(observation, plan, failed, policy())
    assert replan(observation, plan, failed, policy()) == first
    assert (observation, plan) == before


def test_commitments_must_name_planned_work() -> None:
    problem = observe((job("A"),)).problem
    with pytest.raises(InvalidProblemError):
        solve(
            problem, SOLVER, commitments=(Commitment("B", "B1", "M1", 0, False, 1, 1),)
        )
    with pytest.raises(InvalidProblemError):
        solve(
            problem, SOLVER, commitments=(Commitment("A", "A1", "M9", 0, True, 0, 0),)
        )


# ---- published snapshot reads


def reading(payload: dict[str, Any], minutes: int = 0) -> Any:
    data = copy.deepcopy(payload)
    data["generated_at"] = f"2026-10-27T08:0{minutes}:00Z"
    data["snapshot_revision"] = f"rev-{minutes}"
    read_at = datetime.fromisoformat("2026-10-27T08:00:00+00:00")
    clock = FreshnessPolicy(read_at + timedelta(minutes=minutes))
    return parse_snapshot(data, expected_world_id=data["world_id"], policy=clock)


def test_two_published_snapshot_reads_give_only_the_triggers_they_show() -> None:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    first = reading(payload)
    changed = copy.deepcopy(payload)
    changed["equipment"][0]["maintenance_state"] = "UNAVAILABLE"
    changed["equipment"][1]["maintenance_state"] = "AVAILABLE"
    changed["lots"][0]["priority"] = 99
    changed["lots"][1]["eligible_equipment_ids"] = ["CNC-5AX-08"]
    found = snapshot_triggers(first, reading(changed, 1), occurred_tick=5)
    assert [(t.trigger_class, t.subject_id) for t in found] == [
        (T.MAINTENANCE_CHANGED, "CNC-5AX-07"),
        (T.MAINTENANCE_CHANGED, "CNC-5AX-08"),
        (T.PRIORITY_CHANGED, "LOT-001"),
        (T.ELIGIBILITY_CHANGED, "LOT-002"),
    ]
    assert found == snapshot_triggers(first, reading(changed, 1), occurred_tick=5)
    assert snapshot_triggers(first, reading(payload, 1), occurred_tick=5) == ()
    with pytest.raises(ReplanError, match="STALE_OBSERVATION"):
        snapshot_triggers(reading(payload, 1), first, occurred_tick=5)


STATES = ("AVAILABLE", "PLANNED_MAINTENANCE", "IN_MAINTENANCE", "UNAVAILABLE")


@pytest.mark.parametrize(
    ("before", "after"), [(a, b) for a in STATES for b in STATES if a != b]
)
def test_every_maintenance_transition_is_only_a_maintenance_change(
    before: str, after: str
) -> None:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    first, second = copy.deepcopy(payload), copy.deepcopy(payload)
    first["equipment"][0]["maintenance_state"] = before
    second["equipment"][0]["maintenance_state"] = after
    found = snapshot_triggers(reading(first), reading(second, 1), occurred_tick=1)
    assert [t.trigger_class for t in found] == [T.MAINTENANCE_CHANGED]


# ---- a disruption taken from real Simulator transitions


def test_a_simulator_failure_blocks_the_paused_lot_and_replans_the_rest() -> None:
    from manufacturing_simulator import Kernel, ListPublisher, ScenarioEngine, fifo
    from manufacturing_simulator.operations import (
        KINDS,
        EquipmentSpec,
        FacilityConfig,
        FailureSpec,
        LotSpec,
        OperationalFacility,
        RouteSpec,
        VisitSpec,
        scenario_config,
    )

    route = RouteSpec("R1", "rev1", (VisitSpec("V1", "MILL", ("M1", "M2"), 20),))
    config = FacilityConfig(
        world_id="w1",
        equipment=(
            EquipmentSpec("M1", ("MILL",), mttr=40),
            EquipmentSpec("M2", ("MILL",)),
        ),
        routes=(route,),
        lots=tuple(LotSpec(f"L{n}", f"O{n}", "R1", due_at=60) for n in (1, 2, 3, 4)),
        failures=(FailureSpec("M1", 5),),
    )
    publisher = ListPublisher()
    facility = OperationalFacility(config, provider=fifo(), publisher=publisher)
    world = ScenarioEngine(KINDS).initialize(
        scenario_config(config, seed=7, horizon=500)
    )
    jobs = tuple(
        Job(lot.lot_id, (Operation(f"{lot.lot_id}1", 20, ("M1", "M2")),), 0, 60, False)
        for lot in config.lots
    )
    first = replan(observe(jobs, TWO), None, (), policy())
    Kernel(world, facility.handlers()).run(6, 1_000)

    view = facility.physical_view(6, simulation_run_id="run-1", branch_id="PRIMARY")
    reports = {e.equipment_id: e for e in facility.equipment_reports()}
    assert reports["M1"].health == "FAILED"
    machines = tuple(
        machine(n, (6, 45)) if reports[n].health == "FAILED" else machine(n)
        for n in ("M1", "M2")
    )
    running: list[Placement] = []
    interrupted: list[Placement] = []
    for report in facility.lot_reports():
        for step in report.executions:
            if step.ended_at is not None:
                continue
            found = at(report.lot_id, step.equipment_id, step.started_at, 20)
            paused = step.interruptions or reports[step.equipment_id].health == "FAILED"
            (interrupted if paused else running).append(found)
    assert [p.machine_id for p in running] == ["M2"]
    assert [p.machine_id for p in interrupted] == ["M1"]
    observation = observe(
        jobs,
        machines,
        now=6,
        revision=view.state_revision,
        running=tuple(running),
        interrupted=tuple(interrupted),
    )
    # The failure is the Simulator's own event, not a reading of a maintenance label.
    broke = [e for e in publisher.events if e.kind == "EQUIPMENT_FAILED"]
    assert [e.time for e in broke] == [5]
    failed = event(T.MACHINE_FAILED, "M1", 5, name=f"sim:{view.state_revision}:M1")
    result = checked_partial(
        replan(observation, first.as_baseline(), (failed,), policy())
    )
    paused_lot = interrupted[0].job_id
    assert result.blocked_job_ids == (paused_lot,) and not result.scope_complete
    assert paused_lot not in {p.job_id for p in result.placements}
    assert {p.machine_id for p in result.placements} == {"M2"}
    # What the Simulator actually runs on M2 stays there with its real start.
    actual = running[0]
    assert result.running == ((actual.job_id, actual.operation_id),)
    assert actual in result.placements
