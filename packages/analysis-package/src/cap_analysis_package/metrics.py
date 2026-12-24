"""Versioned schedule churn/stability metrics, independent of objectives."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal


def _identity(prefix: str, value: object) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return prefix + hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class MetricDefinitionV1:
    metric_id: str
    version: str
    unit: str
    meaning: str
    formula: str
    direction: Literal["LOWER", "HIGHER", "DESCRIPTIVE"]

    @property
    def definition_id(self) -> str:
        return _identity("md_", self.to_dict())

    def to_dict(self) -> dict[str, str]:
        return {
            "metric_id": self.metric_id,
            "version": self.version,
            "unit": self.unit,
            "meaning": self.meaning,
            "formula": self.formula,
            "direction": self.direction,
        }


SCHEDULE_METRIC_DEFINITIONS_V1 = (
    MetricDefinitionV1(
        "schedule.assignment_changes",
        "1.0.0",
        "operations",
        "Operations assigned to a different machine than baseline.",
        "count(op in intersection where candidate.machine_id != baseline.machine_id)",
        "LOWER",
    ),
    MetricDefinitionV1(
        "schedule.changed_machine_count",
        "1.0.0",
        "machines",
        "Distinct machines whose assignment membership changed.",
        "count(distinct machine in symmetric_difference(baseline memberships, candidate memberships))",
        "LOWER",
    ),
    MetricDefinitionV1(
        "schedule.sequence_pair_disruption",
        "1.0.0",
        "ratio",
        "Fraction of comparable operation pairs whose relative order reverses on a shared machine.",
        "reversed comparable same-machine pairs / all comparable same-machine pairs",
        "LOWER",
    ),
    MetricDefinitionV1(
        "schedule.start_shift_median",
        "1.0.0",
        "seconds",
        "Median absolute start-time displacement for operations present in both plans.",
        "median(abs(candidate.start - baseline.start))",
        "LOWER",
    ),
    MetricDefinitionV1(
        "schedule.changed_assignment_percentage",
        "1.0.0",
        "percent",
        "Percent of unioned operation IDs whose machine assignment changed or was added/removed.",
        "100 * changed operations / union(baseline operation IDs, candidate operation IDs)",
        "LOWER",
    ),
)


@dataclass(frozen=True, slots=True)
class ScheduleOperationV1:
    operation_id: str
    machine_id: str
    sequence: int
    start_seconds: int

    def __post_init__(self) -> None:
        if not all(value.strip() for value in (self.operation_id, self.machine_id)):
            raise ValueError("operation and machine identities must be nonblank")
        if type(self.sequence) is not int or type(self.start_seconds) is not int:
            raise ValueError("sequence and start time must be integers")


@dataclass(frozen=True, slots=True)
class SchedulePlanV1:
    plan_id: str
    operations: tuple[ScheduleOperationV1, ...]

    def __post_init__(self) -> None:
        if not self.plan_id.strip() or not self.operations:
            raise ValueError("plan identity and operations are required")
        ids = tuple(op.operation_id for op in self.operations)
        if len(ids) != len(set(ids)):
            raise ValueError("operation IDs must be unique within a plan")


@dataclass(frozen=True, slots=True)
class ScheduleStabilityV1:
    definition_ids: tuple[str, ...]
    baseline_plan_id: str
    candidate_plan_id: str
    comparable_operation_count: int
    assignment_changes: int
    changed_machine_count: int
    sequence_pair_disruption: Decimal | None
    start_shift_median_seconds: Decimal
    changed_assignment_percentage: Decimal


def compare_schedule_plans_v1(
    baseline: SchedulePlanV1, candidate: SchedulePlanV1
) -> ScheduleStabilityV1:
    """Compare two exact plans; no objective value or objective weights enter."""
    old = {op.operation_id: op for op in baseline.operations}
    new = {op.operation_id: op for op in candidate.operations}
    common = sorted(old.keys() & new.keys())
    changes = sum(old[key].machine_id != new[key].machine_id for key in common)

    def memberships(plan: dict[str, ScheduleOperationV1]) -> dict[str, frozenset[str]]:
        machines: dict[str, set[str]] = {}
        for op in plan.values():
            machines.setdefault(op.machine_id, set()).add(op.operation_id)
        return {machine: frozenset(ids) for machine, ids in machines.items()}

    old_memberships = memberships(old)
    new_memberships = memberships(new)
    changed_machines = sum(
        old_memberships.get(machine, frozenset())
        != new_memberships.get(machine, frozenset())
        for machine in old_memberships.keys() | new_memberships.keys()
    )

    comparable_pairs = 0
    reversed_pairs = 0
    for index, left_id in enumerate(common):
        for right_id in common[index + 1 :]:
            old_left, old_right = old[left_id], old[right_id]
            new_left, new_right = new[left_id], new[right_id]
            if old_left.machine_id != old_right.machine_id:
                continue
            if (
                new_left.machine_id != new_right.machine_id
                or new_left.machine_id != old_left.machine_id
            ):
                continue
            comparable_pairs += 1
            if (old_left.sequence < old_right.sequence) != (
                new_left.sequence < new_right.sequence
            ):
                reversed_pairs += 1

    shifts = sorted(
        abs(new[key].start_seconds - old[key].start_seconds) for key in common
    )
    if shifts:
        middle = len(shifts) // 2
        median = (
            Decimal(shifts[middle])
            if len(shifts) % 2
            else Decimal(shifts[middle - 1] + shifts[middle]) / 2
        )
    else:
        median = Decimal(0)
    universe = old.keys() | new.keys()
    changed = (old.keys() ^ new.keys()) | {
        key for key in common if old[key].machine_id != new[key].machine_id
    }
    percentage = (
        Decimal(100 * len(changed)) / Decimal(len(universe)) if universe else Decimal(0)
    )
    disruption = (
        Decimal(reversed_pairs) / Decimal(comparable_pairs)
        if comparable_pairs
        else None
    )
    return ScheduleStabilityV1(
        definition_ids=tuple(
            item.definition_id for item in SCHEDULE_METRIC_DEFINITIONS_V1
        ),
        baseline_plan_id=baseline.plan_id,
        candidate_plan_id=candidate.plan_id,
        comparable_operation_count=len(common),
        assignment_changes=changes,
        changed_machine_count=changed_machines,
        sequence_pair_disruption=disruption,
        start_shift_median_seconds=median,
        changed_assignment_percentage=percentage,
    )
