"""WP-PERF-006 deterministic synthetic workloads and their raw measurement record.

Every workload and configuration here is a unit-test fixture. Nothing is a
SP-NORMAL/SP-STRESS composition, a BENCH-PERF-SCH measurement or a feasibility claim.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import asdict, replace
from typing import Any

import manufacturing_scheduler.replanning as replanning
import pytest
from manufacturing_scheduler.cpsat import SolveStatus
from manufacturing_scheduler.cpsat_problem import MAX_OPERATIONS, SchedulingProblem
from manufacturing_scheduler.errors import InvalidProblemError, InvalidSeedError
from manufacturing_scheduler.measurement import CEILINGS, ScaleProfile, measure
from manufacturing_scheduler.workload import (
    GENERATOR_VERSION,
    MAX_SEED,
    WorkloadConfig,
    build_workload,
    verify_workload,
)
from scheduler_evaluation.workload_run import (
    NOT_CLAIMED,
    measure_workloads,
    validate_first_operations,
)
from test_replanning import policy

NORMAL = ScaleProfile.SP_NORMAL
STRESS = ScaleProfile.SP_STRESS
ENVIRONMENT = {"host": "unit test, no hardware profile"}


def config(**changes: Any) -> WorkloadConfig:
    fields: dict[str, Any] = {
        "scale": NORMAL,
        "lots": 12,
        "held_lots": 2,
        "tools": 5,
        "min_operations": 1,
        "max_operations": 3,
        "min_duration_ticks": 2,
        "max_duration_ticks": 8,
        "min_eligible_tools": 1,
        "max_eligible_tools": 3,
        "horizon_ticks": 400,
        "max_release_ticks": 20,
        "min_due_slack_ticks": 0,
        "max_due_slack_ticks": 30,
        "max_unavailability_windows": 2,
        "tick_unit": "tick",
    }
    return WorkloadConfig(**(fields | changes))


def digest(value: object) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def hard_violations(
    problem: SchedulingProblem, placements: list[dict[str, Any]]
) -> list[str]:
    """An independent check of every hard constraint on a candidate (test-only)."""
    found: list[str] = []
    machines = {m.machine_id: m for m in problem.machines}
    by_job: dict[str, list[dict[str, Any]]] = {}
    for item in placements:
        by_job.setdefault(item["job_id"], []).append(item)
    for job in problem.jobs:
        placed = sorted(by_job.get(job.job_id, ()), key=lambda p: p["start_tick"])
        if job.held:
            found += [f"held {job.job_id} placed"] * bool(placed)
            continue
        if not placed:
            continue  # deferred, not judged here
        if [p["operation_id"] for p in placed] != [
            o.operation_id for o in job.operations
        ]:
            found.append(f"{job.job_id}: operations missing or out of order")
            continue
        previous_end = job.release_tick
        for item, operation in zip(placed, job.operations, strict=True):
            if item["start_tick"] < previous_end:
                found.append(f"{job.job_id}: precedence or release")
            if item["end_tick"] - item["start_tick"] != operation.duration_ticks:
                found.append(f"{job.job_id}: duration")
            if item["machine_id"] not in operation.eligible_machine_ids:
                found.append(f"{job.job_id}: eligibility")
            if item["end_tick"] > problem.horizon_ticks:
                found.append(f"{job.job_id}: horizon")
            previous_end = item["end_tick"]
    for machine_id, machine in machines.items():
        spans = sorted(
            (p["start_tick"], p["end_tick"])
            for p in placements
            if p["machine_id"] == machine_id
        )
        if any(a[1] > b[0] for a, b in zip(spans, spans[1:], strict=False)):
            found.append(f"{machine_id}: overlap")
        for start, end in spans:
            if any(
                start < w.end_tick and w.start_tick < end for w in machine.unavailable
            ):
                found.append(f"{machine_id}: unavailable window")
    return found


def test_a_workload_is_fully_determined_by_its_config_and_seed() -> None:
    first, again, other = (build_workload(config(), seed) for seed in (5, 5, 6))
    assert first == again and first.workload_id == again.workload_id
    assert first.metadata.problem_sha256 != other.metadata.problem_sha256
    assert first.workload_id != other.workload_id
    meta = first.metadata
    assert meta.generator_version == GENERATOR_VERSION
    assert meta.problem_sha256 == digest(asdict(first.instance.problem))
    assert meta.config_sha256 == digest({**asdict(meta.config), "scale": "SP-NORMAL"})
    assert first.workload_id == f"WL-{GENERATOR_VERSION}-5-{meta.config_sha256[:12]}"
    assert "not the canonical or frozen BENCH-PERF-SCH" in meta.provenance
    record = first.to_record()
    assert json.loads(json.dumps(record)) == record
    assert record["config"]["scale"] == "SP-NORMAL"


@pytest.mark.parametrize(
    "changes",
    [
        {"lots": 13},
        {"held_lots": 3},
        {"tools": 6},
        {"max_operations": 4},
        {"max_duration_ticks": 9},
        {"max_eligible_tools": 4},
        {"horizon_ticks": 401},
        {"max_release_ticks": 21},
        {"max_due_slack_ticks": 31},
        {"max_unavailability_windows": 3},
        {"tick_unit": "minute"},
        {"scale": STRESS},
    ],
)
def test_every_config_field_changes_the_identity(changes: dict[str, Any]) -> None:
    assert (
        build_workload(config(**changes), 1).workload_id
        != build_workload(config(), 1).workload_id
    )


def with_problem(workload: Any, problem: SchedulingProblem) -> Any:
    """The workload with ``problem`` and an identity recomputed to describe it."""
    meta = replace(workload.metadata, problem_sha256=digest(asdict(problem)))
    return replace(
        workload, instance=replace(workload.instance, problem=problem), metadata=meta
    )


def test_the_problem_follows_the_stated_composition() -> None:
    settings = config(lots=40, held_lots=7, tools=9, max_unavailability_windows=3)
    for seed in (0, 1, 2, 3):
        problem = build_workload(settings, seed).instance.problem
        assert len(problem.jobs) == 40 and sum(j.held for j in problem.jobs) == 7
        assert [m.machine_id for m in problem.machines] == [
            f"T{n:03d}" for n in range(9)
        ]
        known = {m.machine_id for m in problem.machines}
        assert problem.horizon_ticks == 400 and problem.tick_unit == "tick"
        for job in problem.jobs:
            assert 1 <= len(job.operations) <= 3 and job.release_tick <= 20
            total = sum(op.duration_ticks for op in job.operations)
            assert 0 <= job.due_tick - job.release_tick - total <= 30
            for op in job.operations:
                assert 2 <= op.duration_ticks <= 8
                assert 1 <= len(op.eligible_machine_ids) <= 3
                assert set(op.eligible_machine_ids) <= known
        assert all(
            len(m.unavailable) <= 3 and m.capacity == 1 for m in problem.machines
        )


def test_the_profile_ceilings_are_reachable_and_not_exceeded() -> None:
    normal = config(lots=110, held_lots=10, tools=50, max_operations=4)
    stress = config(scale=STRESS, lots=250, held_lots=0, tools=100, max_operations=4)
    for settings, scale in ((normal, NORMAL), (stress, STRESS)):
        problem = build_workload(settings, 11).instance.problem
        lots, tools = CEILINGS[scale]
        assert len([j for j in problem.jobs if not j.held]) <= lots
        assert len(problem.machines) <= tools
        assert sum(len(j.operations) for j in problem.jobs) <= MAX_OPERATIONS
    assert len(build_workload(stress, 11).instance.problem.jobs) == 250


@pytest.mark.parametrize(
    "changes",
    [
        {"lots": 102, "held_lots": 1},  # 101 eligible lots on SP-NORMAL
        {"tools": 51},
        {"scale": STRESS, "lots": 251, "held_lots": 0},
        {"scale": STRESS, "tools": 101},
        {"held_lots": 12},
        {"held_lots": -1},
        {"lots": 0, "held_lots": 0},
        {"min_operations": 4, "max_operations": 3},
        {"min_duration_ticks": 9},
        {"min_eligible_tools": 6, "max_eligible_tools": 6},
        {"max_eligible_tools": 6},
        {"lots": 250, "held_lots": 150, "scale": STRESS, "max_operations": 5},
        {"max_release_ticks": 999_990, "max_due_slack_ticks": 30},
        {"max_unavailability_windows": 300},
        {"horizon_ticks": 0},
        {"min_due_slack_ticks": 31},
        {"lots": True},
        {"horizon_ticks": 1.5},
        {"tick_unit": ""},
        {"tick_unit": " tick"},
        {"scale": "SP-NORMAL"},
    ],
)
def test_invalid_compositions_are_rejected_before_any_draw(
    changes: dict[str, Any],
) -> None:
    with pytest.raises(InvalidProblemError):
        config(**changes)


@pytest.mark.parametrize("seed", [-1, True, 1.5, "1", None, MAX_SEED + 1])
def test_invalid_seeds_and_configs_are_rejected(seed: Any) -> None:
    with pytest.raises(InvalidSeedError):
        build_workload(config(), seed)
    with pytest.raises(InvalidProblemError):
        build_workload("config", 1)  # type: ignore[arg-type]


def test_measured_candidates_pass_an_independent_hard_constraint_check() -> None:
    for seed in (1, 2, 3):
        workload = build_workload(config(lots=14, held_lots=3, tools=6), seed)
        record = measure(
            (workload.instance,),
            policy(),
            scale=NORMAL,
            repeats=1,
            environment=ENVIRONMENT,
        )
        run = record["runs"][0]
        assert run["outcome"] == "SOLVER_CANDIDATE" and run["candidate"]
        assert hard_violations(workload.instance.problem, run["candidate"]) == []


def test_the_oracle_itself_rejects_a_broken_candidate() -> None:
    workload = build_workload(config(), 2)
    record = measure(
        (workload.instance,), policy(), scale=NORMAL, repeats=1, environment=ENVIRONMENT
    )
    candidate = record["runs"][0]["candidate"]
    broken = [dict(item) for item in candidate]
    broken[0]["machine_id"] = "T999"
    assert hard_violations(workload.instance.problem, broken)
    clashing = [
        dict(item, machine_id="T000", start_tick=0, end_tick=2)
        for item in candidate[:2]
    ]
    assert any(
        "overlap" in text
        for text in hard_violations(workload.instance.problem, clashing)
    )


def measured(*workloads: Any, **changes: Any) -> dict[str, Any]:
    options: dict[str, Any] = {
        "scale": NORMAL,
        "repeats": 1,
        "environment": ENVIRONMENT,
    }
    return measure_workloads(tuple(workloads), policy(), **(options | changes))


def test_the_record_keeps_the_raw_measurement_untouched_and_replayable() -> None:
    workloads = tuple(build_workload(config(), seed) for seed in (1, 2))
    record = measured(*workloads, repeats=2)
    raw = record["measurement"]
    assert (
        raw["record_class"] == "RAW_UNACCEPTED"
        and raw["independent_validation"] == "NOT_RUN"
    )
    direct = measure(
        tuple(w.instance for w in workloads),
        policy(),
        scale=NORMAL,
        repeats=2,
        environment=ENVIRONMENT,
    )
    for item in (raw, direct):
        for run in item["runs"]:
            del run["wall_time_ms"]
    assert raw == direct
    assert record["record_class"] == "RAW_UNACCEPTED"
    assert record["workload_class"] == "SYNTHETIC_DEVELOPMENT"
    assert record["not_claimed"] == list(NOT_CLAIMED)
    assert json.loads(json.dumps(record)) == record
    # The config and seed in the record rebuild the same workload.
    for item in record["workloads"]:
        settings = dict(item["config"], scale=ScaleProfile(item["config"]["scale"]))
        rebuilt = build_workload(WorkloadConfig(**settings), item["seed"])
        assert rebuilt.workload_id == item["workload_id"]
        assert rebuilt.metadata.problem_sha256 == item["problem_sha256"]
    assert record["accounting"]["runs"] == 4


def test_a_solver_candidate_is_validated_only_where_the_validator_can_read_it() -> None:
    record = measured(build_workload(config(), 1))
    (run,) = record["accounting"]["per_run"]
    check = run["partial_validation"]
    assert run["outcome"] == "SOLVER_CANDIDATE" and run["fallback_status"] is None
    assert check["scope"] == "FIRST_OPERATION_PER_LOT"
    assert check["status"] == "INCOMPLETE" and check["violations"] == []
    assert check["checked_assignments"] == 10  # the 10 eligible lots' first operations
    assert check["omitted_placements"] > 0  # later operations are not judged
    assert {"ROUTE_PRECEDENCE", "MACHINE_CAPACITY", "PLAN_DIGEST_INTEGRITY"} <= set(
        check["unverified"]
    )
    assert record["accounting"]["partial_validation"] == {"INCOMPLETE": 1}
    assert check["status"] != "VALID"  # out of reach until the facts are published


def test_solver_candidate_fallback_failure_and_nothing_are_counted_apart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ok = build_workload(config(), 1)
    tight = build_workload(config(horizon_ticks=3), 1)
    held = build_workload(config(lots=3, held_lots=2, tools=2, max_eligible_tools=2), 1)
    # An intentional fixture, not generator output: its identity is recomputed.
    held_all = with_problem(
        held,
        replace(
            held.instance.problem,
            jobs=tuple(replace(j, held=True) for j in held.instance.problem.jobs),
        ),
    )
    record = measured(ok, tight, held_all)
    outcomes = {r["workload_id"]: r["outcome"] for r in record["accounting"]["per_run"]}
    assert outcomes == {
        ok.workload_id: "SOLVER_CANDIDATE",
        tight.workload_id: "EXPLICIT_FAILURE",
        held_all.workload_id: "NOTHING_PLANNED",
    }
    by_id = {r["workload_id"]: r for r in record["accounting"]["per_run"]}
    for failed in (tight, held_all):
        check = by_id[failed.workload_id]["partial_validation"]
        assert (
            check["status"] == "NOT_RUN"
            and check["reason"] == outcomes[failed.workload_id]
        )

    real = replanning.solve

    def nothing(*args: Any, **options: Any) -> Any:
        return replace(
            real(*args, **options),
            status=SolveStatus.FAILED,
            placements=(),
            objective_ticks=None,
            bound_ticks=None,
            detail="NO_SOLUTION_WITHIN_BUDGET",
        )

    monkeypatch.setattr(replanning, "solve", nothing)
    fallback = measured(ok, tight)
    accounting = fallback["accounting"]
    assert accounting["outcomes"] == {"FALLBACK_CANDIDATE": 1, "EXPLICIT_FAILURE": 1}
    candidate = next(
        r for r in accounting["per_run"] if r["outcome"] == "FALLBACK_CANDIDATE"
    )
    assert candidate["fallback_status"] is not None
    assert candidate["partial_validation"]["status"] in {"INCOMPLETE", "INVALID"}
    assert Counter(accounting["partial_validation"]) == Counter(
        {candidate["partial_validation"]["status"]: 1, "NOT_RUN": 1}
    )


def first_operations(workload: Any) -> list[dict[str, Any]]:
    """Hand-made placements: every eligible lot's first operation, one at a time."""
    placements: list[dict[str, Any]] = []
    clock = 0
    for job in workload.instance.problem.jobs:
        if job.held:
            continue
        first = job.operations[0]
        placements.append(
            {
                "job_id": job.job_id,
                "operation_id": first.operation_id,
                "machine_id": first.eligible_machine_ids[0],
                "start_tick": clock,
                "end_tick": clock + first.duration_ticks,
            }
        )
        clock += first.duration_ticks
    return placements


def test_the_validator_projection_reports_what_it_finds_and_never_feasible() -> None:
    workload = build_workload(config(horizon_ticks=500), 4)
    problem = workload.instance.problem
    placements = first_operations(workload)
    clean = validate_first_operations(problem, placements)
    assert clean["status"] == "INCOMPLETE" and clean["violations"] == []

    machine = dict(placements[0], machine_id="T999")
    assert (
        "BINDING:EQUIPMENT_UNKNOWN"
        in validate_first_operations(problem, [machine, *placements[1:]])["violations"]
    )

    ineligible = next(
        m.machine_id
        for m in problem.machines
        if m.machine_id not in problem.jobs[0].operations[0].eligible_machine_ids
    )
    wrong = dict(placements[0], machine_id=ineligible)
    result = validate_first_operations(problem, [wrong, *placements[1:]])
    assert result["status"] == "INVALID"
    assert "ELIGIBILITY:EQUIPMENT_NOT_ELIGIBLE" in result["violations"]

    late = dict(
        placements[0],
        start_tick=problem.horizon_ticks,
        end_tick=problem.horizon_ticks + 5,
    )
    assert (
        "PLAN:OUTSIDE_HORIZON"
        in validate_first_operations(problem, [late, *placements[1:]])["violations"]
    )

    # Two lots that can share a machine, placed on it at overlapping times.
    first_eligible = {
        j.job_id: j.operations[0].eligible_machine_ids for j in problem.jobs
    }
    other = next(
        item
        for item in placements[1:]
        if set(first_eligible[item["job_id"]])
        & set(first_eligible[placements[0]["job_id"]])
    )
    shared = sorted(
        set(first_eligible[other["job_id"]])
        & set(first_eligible[placements[0]["job_id"]])
    )[0]
    clash = [
        dict(placements[0], machine_id=shared, start_tick=0, end_tick=5),
        dict(other, machine_id=shared, start_tick=2, end_tick=7),
    ]
    overlapped = validate_first_operations(problem, clash)
    assert overlapped["status"] == "INVALID"
    assert overlapped["violations"] == ["OVERLAPPING_ASSIGNMENTS:EQUIPMENT_OVERLAP"]


def test_later_operations_held_lots_and_non_candidates_are_not_judged() -> None:
    workload = build_workload(config(), 3)
    problem = workload.instance.problem
    later = [
        {
            "job_id": j.job_id,
            "operation_id": j.operations[-1].operation_id,
            "machine_id": j.operations[-1].eligible_machine_ids[0],
            "start_tick": 0,
            "end_tick": 1,
        }
        for j in problem.jobs
        if len(j.operations) > 1 and not j.held
    ]
    assert later
    skipped = validate_first_operations(problem, later)
    assert skipped["status"] == "NOT_RUN" and skipped["checked_assignments"] == 0
    assert skipped["omitted_placements"] == len(later)
    held = next(j for j in problem.jobs if j.held)
    ghost = dict(
        first_operations(workload)[0],
        job_id=held.job_id,
        operation_id=held.operations[0].operation_id,
    )
    result = validate_first_operations(problem, [ghost])
    assert result["status"] == "NOT_RUN" and result["omitted_placements"] == 1
    with pytest.raises(InvalidProblemError):
        validate_first_operations("problem", [])  # type: ignore[arg-type]


def refuse_measurement(*_args: Any, **_options: Any) -> Any:
    raise AssertionError("measure was called for a workload with a bad identity")


def forged() -> dict[str, Any]:
    """Each way a Workload's identity can disagree with what would be measured."""
    base = build_workload(config(), 1)
    other = build_workload(config(), 2)
    problem = base.instance.problem
    smaller = replace(problem, jobs=problem.jobs[:-1])
    meta = base.metadata
    return {
        "problem replaced, metadata kept": replace(
            base, instance=replace(base.instance, problem=smaller)
        ),
        "problem from another seed": replace(
            base, instance=replace(base.instance, problem=other.instance.problem)
        ),
        "problem digest altered": replace(
            base, metadata=replace(meta, problem_sha256="0" * 64)
        ),
        "config digest altered": replace(
            base, metadata=replace(meta, config_sha256="0" * 64)
        ),
        "config replaced, digest kept": replace(
            base, metadata=replace(meta, config=config(max_duration_ticks=9))
        ),
        "seed changed": replace(base, metadata=replace(meta, seed=2)),
        "instance id changed": replace(
            base, instance=replace(base.instance, instance_id="WL-1.0.0-1-aaaaaaaaaaaa")
        ),
        "generator version claimed": replace(
            base, metadata=replace(meta, generator_version="9.9.9")
        ),
        "provenance relabelled": replace(
            base, metadata=replace(meta, provenance="CANONICAL BENCH-PERF-SCH")
        ),
        "recipe stream changed": replace(
            base, metadata=replace(meta, stream_name="other")
        ),
        "seed out of range": replace(base, metadata=replace(meta, seed=-1)),
    }


@pytest.mark.parametrize("name", list(forged()))
def test_a_workload_whose_identity_is_not_its_problem_is_rejected_before_measuring(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import scheduler_evaluation.workload_run as module

    monkeypatch.setattr(module, "measure", refuse_measurement)
    bad = forged()[name]
    with pytest.raises((InvalidProblemError, InvalidSeedError)):
        verify_workload(bad)
    with pytest.raises((InvalidProblemError, InvalidSeedError)):
        measured(build_workload(config(), 3), bad)  # a good one first changes nothing


def test_an_internally_consistent_replacement_problem_is_measured_under_its_own_digest() -> (
    None
):
    base = build_workload(config(), 1)
    smaller = replace(base.instance.problem, jobs=base.instance.problem.jobs[:-1])
    mine = with_problem(base, smaller)
    verify_workload(mine)
    record = measured(mine)
    assert record["workloads"][0]["problem_sha256"] == digest(asdict(smaller))
    assert record["workloads"][0]["problem_sha256"] != base.metadata.problem_sha256
    assert record["measurement"]["compositions"][mine.workload_id]["lots"] == 11


def test_a_built_workload_always_verifies_and_other_values_do_not() -> None:
    for seed in (0, 1, 7):
        verify_workload(build_workload(config(), seed))
    for value in (None, "workload", build_workload(config(), 1).instance):
        with pytest.raises(InvalidProblemError, match="Workload is required"):
            verify_workload(value)  # type: ignore[arg-type]


def test_measurement_inputs_are_checked_before_any_solve() -> None:
    workload = build_workload(config(), 1)
    stress = build_workload(config(scale=STRESS), 1)
    invalid: list[Any] = [(), [workload], (workload.instance,), (workload, "x")]
    for bad in invalid:
        with pytest.raises(InvalidProblemError, match="non-empty tuple of Workload"):
            measure_workloads(
                bad, policy(), scale=NORMAL, repeats=1, environment=ENVIRONMENT
            )
    with pytest.raises(InvalidProblemError, match="was built for"):
        measured(stress)
    with pytest.raises(InvalidProblemError, match="repeats"):
        measured(workload, repeats=0)
    with pytest.raises(InvalidProblemError, match="environment"):
        measured(workload, environment={})
    with pytest.raises(InvalidProblemError, match="unique"):
        measured(workload, workload)
