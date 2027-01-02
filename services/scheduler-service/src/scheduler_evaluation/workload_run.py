"""Raw measurement of synthetic workloads with a partial independent check (WP-PERF-006).

This lives outside ``manufacturing_scheduler`` on purpose: the planner package must not
use the validator, and the validator must not import the planner.

``measure_workloads`` runs ``measurement.measure`` unchanged over built workloads and
keeps its record untouched under ``measurement``. Beside it, ``accounting`` names every
outcome of a run apart: a solver candidate, a fallback candidate, an explicit failure
(no plan) and nothing to plan. ``partial_validation`` runs the independent
``schedule_validator`` over each candidate, but only over the part of it the published
contracts can state: the snapshot holds one route position per lot, so the validator
can read the first operation of each lot and no later one (it flags anything else as
``ROUTE_STEP_UNVERIFIED``). Its best verdict today is ``INCOMPLETE``, never ``VALID``,
and it lists what it cannot establish. So no candidate here is called feasible: the
scheduler's own answer, the fallback status and the validator's verdict stay separate.

The record is ``RAW_UNACCEPTED``. It selects no profile, sample count, repetition or
metric formula, and it is not BENCH-PERF-SCH, NFR-PERF-008 or NFR-CAP-006/007 evidence.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from manufacturing_scheduler.cpsat_problem import MAX_TICKS, SchedulingProblem
from manufacturing_scheduler.errors import InvalidProblemError
from manufacturing_scheduler.measurement import ScaleProfile, measure
from manufacturing_scheduler.plans import (
    AffectedEquipment,
    AffectedMaterial,
    Assignment,
    Assumption,
    Candidate,
    Comparison,
    Computed,
    Direction,
    Generation,
    GenerationKind,
    Horizon,
    ObjectiveProfile,
    ObjectiveTerm,
    PredictedObjective,
    Rationale,
    RecoveryPlan,
    SourceSnapshot,
)
from manufacturing_scheduler.replanning import ReplanPolicy
from manufacturing_scheduler.workload import Workload, verify_workload
from schedule_validator import validate

RECORD_CLASS = "RAW_UNACCEPTED"
SCHEMA_VERSION = "scheduler.workload-measurement.v1"
VALIDATION_SCOPE = "FIRST_OPERATION_PER_LOT"
WORLD_ID = "SYNTHETIC-WORKLOAD"
NOT_CLAIMED = (
    "BENCH-PERF-SCH",
    "NFR-PERF-008",
    "NFR-CAP-006",
    "NFR-CAP-007",
    "feasibility of any candidate",
    "canonical SP-NORMAL or SP-STRESS composition",
)

#: ``measurement`` outcome -> the name this record uses; a failure is not a candidate.
OUTCOMES = {
    "SOLVER_CANDIDATE": "SOLVER_CANDIDATE",
    "FALLBACK_CANDIDATE": "FALLBACK_CANDIDATE",
    "NO_PLAN": "EXPLICIT_FAILURE",
    "NOTHING_PLANNED": "NOTHING_PLANNED",
}

#: Validator inputs state time in seconds from here; only the order matters to it.
_BASE = datetime(2000, 1, 1, tzinfo=UTC)
_LONG = timedelta(seconds=2 * MAX_TICKS)


def _at(tick: int) -> datetime:
    return _BASE + timedelta(seconds=tick)


def _stamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _snapshot(problem: SchedulingProblem) -> dict[str, Any]:
    """Core scheduling snapshot of the first operation of every eligible lot."""
    return {
        "contract_version": "core.scheduling-snapshot.v1",
        "world_id": WORLD_ID,
        "snapshot_revision": "workload-snapshot-1",
        "generated_at": _stamp(_BASE - timedelta(seconds=60)),
        "freshness": {"status": "FRESH", "valid_until": _stamp(_BASE + _LONG)},
        "lots": [
            {
                "id": job.job_id,
                "revision": "lot-r1",
                "route_position": {
                    "route_id": f"ROUTE-{job.job_id}",
                    "visit_id": job.operations[0].operation_id,
                    "position": 0,
                    "operation_class_id": "SYNTHETIC",
                },
                "priority": 0,
                "due_at": _stamp(_at(job.due_tick)),
                "eligible_equipment_ids": list(job.operations[0].eligible_machine_ids),
            }
            for job in problem.jobs
            if not job.held
        ],
        "equipment": [
            {
                "id": machine.machine_id,
                "revision": "equipment-r1",
                # Unavailability windows have no place in the published snapshot.
                "maintenance_state": "AVAILABLE",
            }
            for machine in problem.machines
        ],
        "current_schedule_version": None,
    }


def _plan(problem: SchedulingProblem, first: Sequence[Mapping[str, Any]]) -> Any:
    assignments = tuple(
        Assignment(
            assignment_id=f"A-{item['job_id']}-{item['operation_id']}",
            lot_id=item["job_id"],
            lot_revision="lot-r1",
            route_id=f"ROUTE-{item['job_id']}",
            visit_id=item["operation_id"],
            equipment_id=item["machine_id"],
            equipment_revision="equipment-r1",
            start_at=_at(item["start_tick"]),
            end_at=_at(item["end_tick"]),
        )
        for item in first
    )
    candidate = Candidate(
        candidate_id="CANDIDATE-1",
        algorithm_id="measured-candidate",
        algorithm_version="1",
        horizon=Horizon(_BASE, _at(problem.horizon_ticks)),
        assignments=assignments,
        predicted_objectives=(
            PredictedObjective("TOTAL_TARDINESS", "ticks", Computed.NOT_COMPUTED),
        ),
    )
    plan = RecoveryPlan(
        recovery_plan_id="PLAN-WORKLOAD",
        incident_id="INCIDENT-WORKLOAD",
        world_id=WORLD_ID,
        source_snapshot=SourceSnapshot(
            "workload-snapshot-1", _BASE - timedelta(seconds=60)
        ),
        base_schedule_version=None,
        generated_at=_BASE - timedelta(seconds=30),
        valid_until=_BASE + _LONG,
        generation=Generation(GenerationKind.GENERATOR_OUTPUT, "workload-run", "1"),
        affected_material=tuple(
            AffectedMaterial(a.lot_id, a.lot_revision, a.route_id, a.visit_id, 0)
            for a in assignments
        ),
        affected_equipment=tuple(
            AffectedEquipment(e, "equipment-r1")
            for e in sorted({a.equipment_id for a in assignments})
        ),
        assumptions=(Assumption("A1", "synthetic workload projection"),),
        objective_profile=ObjectiveProfile(
            "PROFILE-WORKLOAD",
            "1",
            "LEXICOGRAPHIC",
            (ObjectiveTerm("TOTAL_TARDINESS", "ticks", Direction.MINIMIZE, 1.0),),
        ),
        candidate_schedules=(candidate,),
        recommended_candidate_id="CANDIDATE-1",
        comparison=Comparison(),
        rationale=Rationale(),
    )
    return plan.to_wire()


def validate_first_operations(
    problem: SchedulingProblem, placements: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """Judge the first-operation placements of ``placements`` with the validator.

    Later operations are counted as ``omitted_placements`` and are not judged. The
    answer is never a feasibility claim: ``VALID`` is out of reach until the producers
    of the missing facts exist, and what stays unverified is listed.
    """
    if not isinstance(problem, SchedulingProblem):
        raise InvalidProblemError("a SchedulingProblem is required")
    first_ids = {
        job.job_id: job.operations[0].operation_id
        for job in problem.jobs
        if not job.held
    }
    first = [p for p in placements if first_ids.get(p["job_id"]) == p["operation_id"]]
    omitted = len(placements) - len(first)
    base: dict[str, Any] = {
        "scope": VALIDATION_SCOPE,
        "checked_assignments": len(first),
        "omitted_placements": omitted,
    }
    if not first:
        return {**base, "status": "NOT_RUN", "reason": "NO_FIRST_OPERATION_PLACEMENT"}
    report = validate(_plan(problem, first), _snapshot(problem), now=_BASE)
    return {
        **base,
        "status": report.status.value,
        "violations": sorted({f"{v.scope}:{v.code}" for v in report.violations}),
        "unverified": list(report.unverified),
        "validator_id": report.validator_id,
        "validator_version": report.validator_version,
    }


def measure_workloads(
    workloads: tuple[Workload, ...],
    policy: ReplanPolicy,
    *,
    scale: ScaleProfile,
    repeats: int,
    environment: Mapping[str, str],
) -> dict[str, Any]:
    """Measure ``workloads`` with ``measurement.measure`` and account for each run."""
    if (
        not isinstance(workloads, tuple)
        or not workloads
        or not all(isinstance(item, Workload) for item in workloads)
    ):
        raise InvalidProblemError("workloads must be a non-empty tuple of Workload")
    for item in workloads:
        # Identity is settled before measurement starts, never inside its timing.
        verify_workload(item)
        if item.metadata.config.scale is not scale:
            raise InvalidProblemError(
                f"{item.workload_id} was built for {item.metadata.config.scale}"
            )
    record = measure(
        tuple(item.instance for item in workloads),
        policy,
        scale=scale,
        repeats=repeats,
        environment=environment,
    )
    problems = {item.workload_id: item.instance.problem for item in workloads}
    runs: list[dict[str, Any]] = []
    for run in record["runs"]:
        outcome = OUTCOMES[run["outcome"]]
        validation = (
            validate_first_operations(problems[run["instance_id"]], run["candidate"])
            if run["candidate"]
            else {"scope": VALIDATION_SCOPE, "status": "NOT_RUN", "reason": outcome}
        )
        runs.append(
            {
                "workload_id": run["instance_id"],
                "outcome": outcome,
                "fallback_status": run["fallback_status"],
                "partial_validation": validation,
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "record_class": RECORD_CLASS,
        "workload_class": "SYNTHETIC_DEVELOPMENT",
        "not_claimed": list(NOT_CLAIMED),
        "workloads": [item.to_record() for item in workloads],
        "measurement": record,
        "accounting": {
            "runs": len(runs),
            "outcomes": dict(Counter(item["outcome"] for item in runs)),
            "partial_validation": dict(
                Counter(item["partial_validation"]["status"] for item in runs)
            ),
            "per_run": runs,
        },
    }


__all__ = [
    "NOT_CLAIMED",
    "OUTCOMES",
    "RECORD_CLASS",
    "VALIDATION_SCOPE",
    "measure_workloads",
    "validate_first_operations",
]
