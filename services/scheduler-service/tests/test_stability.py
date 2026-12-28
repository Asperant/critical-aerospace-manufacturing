"""Schedule stability through the AnalysisPackage (WP-SCH-007; FR-SCH-011).

The Scheduler computes no stability formula of its own: it maps placements onto the
versioned ``cap_analysis_package`` plans and returns that package's comparison. These
are component tests on synthetic placements of that adapter. They are not
BENCH-SCH-001, BENCH-RQ2-001 or any acceptance evidence.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import replace
from decimal import Decimal
from typing import Any

import manufacturing_scheduler.replanning as module
import pytest
from cap_analysis_package import (
    ScheduleOperationV1,
    SchedulePlanV1,
    ScheduleStabilityV1,
    compare_schedule_plans_v1,
)
from cap_analysis_package.metrics import SCHEDULE_METRIC_DEFINITIONS_V1
from manufacturing_scheduler.cpsat import Placement, ProfileMode, SolverProfile
from manufacturing_scheduler.cpsat_problem import (
    Job,
    Machine,
    Operation,
    SchedulingProblem,
)
from manufacturing_scheduler.errors import ReplanError
from manufacturing_scheduler.replanning import (
    Baseline,
    Observation,
    Progress,
    ProgressState,
    ReplanPolicy,
    ReplanResult,
    Trigger,
    TriggerClass,
    run_rolling_horizon,
)

SECONDS = 60  # a fixture tick length; the code under test has no default


def put(
    job_id: str, machine: str, start: int, length: int = 10, op: str | None = None
) -> Placement:
    return Placement(job_id, op or f"{job_id}1", machine, start, start + length)


def plan(*placements: Placement, revision: str = "r0") -> Baseline:
    return Baseline("w1", revision, 0, 0, placements)


def compare(
    before: tuple[Placement, ...], after: tuple[Placement, ...]
) -> ScheduleStabilityV1:
    found = module.schedule_stability(
        plan(*before), "w1", "r1", after, seconds_per_tick=SECONDS
    )
    assert found is not None
    return found


def key(job_id: str, op: str | None = None) -> str:
    """The expected package operation id, written out independently."""
    return json.dumps([job_id, op or f"{job_id}1"], separators=(",", ":"))


# ---- AnalysisPackage semantics, reached through the adapter


def test_shared_assignment_membership_and_union_semantics() -> None:
    before = (put("A", "M1", 0), put("B", "M1", 10), put("C", "M2", 0))
    after = (put("A", "M2", 0), put("B", "M1", 30), put("C", "M2", 0))
    found = compare(before, after)
    assert found.comparable_operation_count == 3
    assert found.assignment_changes == 1  # machine only: B's start move is not one
    assert found.changed_machine_count == 2  # M1 lost A; M2 gained it
    assert found.sequence_pair_disruption is None  # no pair shares a machine in both
    assert found.start_shift_median_seconds == Decimal(0)  # shifts 0, 0 and 1200 s
    assert found.changed_assignment_percentage == Decimal(100) / Decimal(3)


def test_sequence_disruption_is_the_share_of_reversed_pairs() -> None:
    before = (put("A", "M1", 0), put("B", "M1", 10), put("C", "M1", 20))
    after = (put("C", "M1", 0), put("A", "M1", 10), put("B", "M1", 20))
    found = compare(before, after)
    # A<B keeps its order; A<C and B<C reverse: 2 of the 3 comparable pairs.
    assert found.sequence_pair_disruption == Decimal(2) / Decimal(3)
    assert found.assignment_changes == 0 and found.changed_machine_count == 0
    # Shifts of 10, 10 and 20 ticks: the median is 10 ticks.
    assert found.start_shift_median_seconds == Decimal(10 * SECONDS)
    assert found.changed_assignment_percentage == Decimal(0)


def test_added_and_removed_operations_count_over_the_union() -> None:
    found = compare(
        (put("A", "M1", 0), put("B", "M1", 10)),
        (put("A", "M1", 0), put("C", "M1", 10)),
    )
    assert found.comparable_operation_count == 1
    assert found.assignment_changes == 0
    assert found.changed_machine_count == 1  # M1's membership changed
    assert found.sequence_pair_disruption is None
    assert found.changed_assignment_percentage == Decimal(200) / Decimal(3)


def test_plans_without_a_common_operation_are_wholly_changed() -> None:
    found = compare((put("A", "M1", 0),), (put("B", "M1", 0),))
    assert found.comparable_operation_count == 0
    assert found.assignment_changes == 0
    assert found.changed_machine_count == 1
    assert found.sequence_pair_disruption is None
    assert found.start_shift_median_seconds == Decimal(0)
    assert found.changed_assignment_percentage == Decimal(100)


def test_an_unchanged_schedule_has_no_churn() -> None:
    placements = (put("A", "M1", 0), put("B", "M1", 10))
    found = compare(placements, placements)
    assert (
        found.assignment_changes,
        found.changed_machine_count,
        found.sequence_pair_disruption,
        found.start_shift_median_seconds,
        found.changed_assignment_percentage,
    ) == (0, 0, Decimal(0), Decimal(0), Decimal(0))


def test_the_metric_definitions_are_the_packages_not_a_copy() -> None:
    found = compare((put("A", "M1", 0),), (put("A", "M1", 5),))
    assert found.definition_ids == tuple(
        item.definition_id for item in SCHEDULE_METRIC_DEFINITIONS_V1
    )
    assert isinstance(found, ScheduleStabilityV1)


def test_without_a_comparison_there_is_no_value() -> None:
    one = (put("A", "M1", 0),)
    kwargs: dict[str, Any] = {"seconds_per_tick": SECONDS}
    assert module.schedule_stability(None, "w1", "r1", one, **kwargs) is None
    assert module.schedule_stability(plan(), "w1", "r1", one, **kwargs) is None
    assert module.schedule_stability(plan(*one), "w1", "r1", (), **kwargs) is None


# ---- identity, order and scale


def test_scheduler_pairs_map_to_unambiguous_package_ids() -> None:
    pairs = [("a:b", "c"), ("a", "b:c"), ("a-b", "c"), ("a", "b-c"), ('a","b', "c")]
    ids = [module.package_operation_id(job, op) for job, op in pairs]
    assert len(set(ids)) == len(pairs)
    assert ids[0] == key("a:b", "c")
    assert f"{pairs[0][0]}:{pairs[0][1]}" == f"{pairs[1][0]}:{pairs[1][1]}"  # naive
    colliding = (put("a:b", "M1", 0, op="c"), put("a", "M1", 10, op="b:c"))
    both = module.schedule_plan("w1", "r1", SECONDS, colliding)
    assert {item.operation_id for item in both.operations} == {ids[0], ids[1]}


def test_a_renamed_pair_is_a_different_operation() -> None:
    found = compare((put("a:b", "M1", 0, op="c"),), (put("a", "M1", 0, op="b:c"),))
    assert found.comparable_operation_count == 0
    assert found.changed_assignment_percentage == Decimal(100)


def test_sequence_ranks_are_per_machine_and_break_ties_deterministically() -> None:
    placements = (
        put("C", "M1", 0, 10),
        put("A", "M1", 0, 10),
        put("B", "M1", 0, 5),
        put("D", "M2", 3, 4),
    )
    expected = {key("B"): 0, key("A"): 1, key("C"): 2, key("D"): 0}
    for order in itertools.permutations(placements):
        built = module.schedule_plan("w1", "r1", SECONDS, order)
        assert {o.operation_id: o.sequence for o in built.operations} == expected
        assert built == module.schedule_plan("w1", "r1", SECONDS, placements)


def test_start_times_are_ticks_times_the_stated_scale() -> None:
    placements = (put("A", "M1", 0), put("B", "M1", 7))
    for scale in (1, 60, 3600):
        built = module.schedule_plan("w1", "r1", scale, placements)
        starts = {o.operation_id: o.start_seconds for o in built.operations}
        assert starts == {key("A"): 0, key("B"): 7 * scale}


def test_plan_ids_are_deterministic_and_bind_every_input() -> None:
    placements = (put("A", "M1", 0), put("B", "M2", 5))
    body = {
        "scope": "scheduler.local-schedule-comparison.v1",
        "world_id": "w1",
        "state_revision": "r1",
        "seconds_per_tick": SECONDS,
        "placements": [["A", "A1", "M1", 0, 10], ["B", "B1", "M2", 5, 15]],
    }
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    expected = "sch-local-plan-" + hashlib.sha256(text.encode()).hexdigest()

    def ident(
        placed: tuple[Placement, ...] = placements,
        *,
        world: str = "w1",
        revision: str = "r1",
        scale: int = SECONDS,
    ) -> str:
        return module.local_plan_id(world, revision, scale, placed)

    other = placements[1]
    assert ident() == expected and ident(placements[::-1]) == expected
    variants = {
        ident(world="w2"),
        ident(revision="r2"),
        ident(scale=SECONDS + 1),
        ident((put("A", "M2", 0), other)),  # another machine
        ident((put("A", "M1", 1), other)),  # another start and end
        ident((put("A", "M1", 0, 11), other)),  # another end
        ident(placements[:1]),  # an operation fewer
    }
    assert expected not in variants and len(variants) == 7
    built = module.schedule_plan("w1", "r1", SECONDS, placements)
    assert built.plan_id == expected


@pytest.mark.parametrize("bad", [None, 0, -1, True, 1.5, "60"])
def test_an_invalid_tick_length_is_refused_never_replaced(bad: Any) -> None:
    placements = (put("A", "M1", 0),)
    with pytest.raises(ReplanError, match="seconds_per_tick"):
        module.schedule_plan("w1", "r1", bad, placements)
    with pytest.raises(ReplanError, match="seconds_per_tick"):
        module.schedule_stability(
            plan(*placements), "w1", "r1", placements, seconds_per_tick=bad
        )
    # Even when nothing could be compared, a baseline needs the scale stated.
    with pytest.raises(ReplanError, match="seconds_per_tick"):
        module.schedule_stability(plan(), "w1", "r1", placements, seconds_per_tick=bad)


# ---- through replan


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
        "accepted": frozenset(TriggerClass),
        "solver": SolverProfile(ProfileMode.OPERATIONAL, 10.0, 1, 7),
    }
    return ReplanPolicy(**(base | changes))


def job(name: str, *, due: int = 100, held: bool = False) -> Job:
    return Job(name, (Operation(f"{name}1", 10, ("M1",)),), 0, due, held)


def observe(
    jobs: tuple[Job, ...], *, now: int = 0, tick_unit: str = "tick"
) -> Observation:
    problem = SchedulingProblem(tick_unit, 200, (Machine("M1", 1, ()),), jobs)
    progress = tuple(
        Progress(j.job_id, j.operations[0].operation_id, ProgressState.NOT_STARTED)
        for j in jobs
    )
    return Observation("w1", "r1", now, problem, progress)


def reordering(
    *, seconds_per_tick: int, tick_unit: str = "tick"
) -> tuple[Baseline, ReplanResult]:
    """B is due soon, so a high tardiness weight swaps the two commitments."""
    jobs = (job("A", due=100), job("B", due=10))
    start = plan(put("A", "M1", 0), put("B", "M1", 10))
    changed = Trigger("e1", TriggerClass.PRIORITY_CHANGED, "w1", "B", 0)
    result = module.replan(
        observe(jobs, tick_unit=tick_unit),
        start,
        (changed,),
        policy(tardiness_weight=3),
        seconds_per_tick=seconds_per_tick,
    )
    return start, result


def test_replan_returns_the_package_comparison_of_its_exact_plans() -> None:
    start, result = reordering(seconds_per_tick=SECONDS)
    assert {p.job_id: (p.machine_id, p.start_tick) for p in result.placements} == {
        "A": ("M1", 10),
        "B": ("M1", 0),
    }
    before = SchedulePlanV1(
        module.local_plan_id("w1", "r0", SECONDS, start.placements),
        (
            ScheduleOperationV1(key("A"), "M1", 0, 0),
            ScheduleOperationV1(key("B"), "M1", 1, 10 * SECONDS),
        ),
    )
    after = SchedulePlanV1(
        module.local_plan_id("w1", "r1", SECONDS, result.placements),
        (
            ScheduleOperationV1(key("B"), "M1", 0, 0),
            ScheduleOperationV1(key("A"), "M1", 1, 10 * SECONDS),
        ),
    )
    assert result.stability == compare_schedule_plans_v1(before, after)
    assert result.stability is not None
    assert result.stability.baseline_plan_id != result.stability.candidate_plan_id


def test_a_baseline_needs_the_tick_length_before_anything_is_solved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def never(*args: Any, **options: Any) -> Any:
        raise AssertionError("solved before the scale was checked")

    monkeypatch.setattr(module, "solve", never)
    jobs = (job("A"),)
    start = plan(put("A", "M1", 0))
    invalid: list[Any] = [None, 0, True, 2.5]
    for bad in invalid:
        with pytest.raises(ReplanError, match="seconds_per_tick"):
            module.replan(observe(jobs), start, (), policy(), seconds_per_tick=bad)
    with pytest.raises(ReplanError, match="seconds_per_tick"):
        module.replan(observe(jobs), start, (), policy())


def test_without_a_baseline_nothing_is_compared_and_no_scale_is_needed() -> None:
    result = module.replan(observe((job("A"),)), None, (), policy())
    assert result.feasible and result.stability is None
    with pytest.raises(ReplanError, match="seconds_per_tick"):
        module.replan(observe((job("A"),)), None, (), policy(), seconds_per_tick=0)


def test_a_candidate_without_placements_has_no_comparison() -> None:
    result = module.replan(
        observe((job("A", held=True),)),
        plan(put("A", "M1", 20)),
        (),
        policy(),
        seconds_per_tick=SECONDS,
    )
    assert result.feasible and result.placements == ()
    assert result.stability is None


def test_an_unchanged_plan_is_compared_as_no_churn() -> None:
    jobs = (job("A", due=200), job("B", due=200))
    result = module.replan(
        observe(jobs, now=1),
        plan(put("A", "M1", 100), put("B", "M1", 120)),
        (),
        policy(),
        seconds_per_tick=SECONDS,
    )
    assert result.action is module.ReplanAction.NO_ACTION
    found = result.stability
    assert found is not None and found.comparable_operation_count == 2
    assert found.assignment_changes == 0
    assert found.sequence_pair_disruption == Decimal(0)
    assert found.changed_assignment_percentage == Decimal(0)


def test_the_tick_unit_is_never_read_as_a_time_unit() -> None:
    _, plain = reordering(seconds_per_tick=SECONDS)
    _, named = reordering(seconds_per_tick=SECONDS, tick_unit="minute")
    assert plain.stability == named.stability


def test_stability_never_enters_the_solve(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[tuple[Any, ...]]] = []
    real = module.solve

    def spy(problem: Any, profile: Any, **options: Any) -> Any:
        seen[-1].append(
            (
                problem,
                profile,
                options.get("commitments"),
                options.get("tardiness_weight"),
            )
        )
        return real(problem, profile, **options)

    monkeypatch.setattr(module, "solve", spy)
    results = []
    for scale in (1, 3600):
        seen.append([])
        results.append(reordering(seconds_per_tick=scale)[1])
    fast, slow = results
    assert seen[0] and seen[0] == seen[1]  # same problem, commitments and weights
    assert replace(fast, stability=None) == replace(slow, stability=None)
    assert fast.stability is not None and slow.stability is not None
    assert slow.stability.start_shift_median_seconds == (
        fast.stability.start_shift_median_seconds * 3600
    )


def test_the_rolling_loop_needs_a_stated_tick_length() -> None:
    steps = [(observe((job("A"),)), ())]
    with pytest.raises(TypeError):
        run_rolling_horizon(steps, policy(), adopt=lambda r: True)  # pyright: ignore
    with pytest.raises(ReplanError, match="seconds_per_tick"):
        run_rolling_horizon(steps, policy(), adopt=lambda r: True, seconds_per_tick=0)
    taken = run_rolling_horizon(
        steps + steps, policy(), adopt=lambda r: True, seconds_per_tick=SECONDS
    )
    assert taken[0].stability is None and taken[1].stability is not None
