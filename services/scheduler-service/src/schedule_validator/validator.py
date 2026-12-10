"""Independent hard-constraint validation of a recovery plan against its snapshot.

The planner never certifies itself: ``validation_result`` and every producer score are
never read. The check is a pure, deterministic function of the plan wire payload, the
snapshot wire payload and an explicit UTC ``now``. It is total: a malformed input or a
bad clock is an ``INVALID`` report with a stable code, not an exception, and nothing is
filled in for a missing field. It judges; it activates, approves and executes nothing.

A report is ``VALID`` only if every canonical constraint was checked and satisfied. With
the published snapshot, some constraints cannot be checked (see ``model.COVERAGE``), so
the best outcome today is ``INCOMPLETE``, and the report always lists what is unverified.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from schedule_validator.model import (
    VALIDATOR_ID,
    VALIDATOR_VERSION,
    CandidateReport,
    Constraint,
    Status,
    ValidationReport,
    Violation,
    unverified,
)
from schedule_validator.reader import (
    Assignment,
    Candidate,
    Malformed,
    Plan,
    Snapshot,
    read_plan,
    read_snapshot,
)

BINDING = "BINDING"
FRESHNESS = "FRESHNESS"
INDEPENDENCE = "INDEPENDENCE"
PLAN = "PLAN"
INPUT = "INPUT"
_UNAVAILABLE = ("IN_MAINTENANCE", "UNAVAILABLE")


def _verdict(violations: tuple[Violation, ...]) -> Status:
    if violations:
        return Status.INVALID
    return Status.INCOMPLETE if unverified() else Status.VALID


def _rejected(
    code: str,
    subject: str | None = None,
    now: datetime | None = None,
    plan: Plan | None = None,
) -> ValidationReport:
    return ValidationReport(
        status=Status.INVALID,
        validator_id=VALIDATOR_ID,
        validator_version=VALIDATOR_VERSION,
        checked_at=now,
        world_id=plan.world_id if plan else None,
        snapshot_revision=plan.snapshot_revision if plan else None,
        plan_id=plan.plan_id if plan else None,
        plan_content_digest=plan.content_digest if plan else None,
        recommended_candidate_id=plan.recommended_candidate_id if plan else None,
        plan_violations=(Violation(INPUT, code, subject),),
        candidates=(),
        unverified=unverified(),
    )


def _plan_violations(plan: Plan, snap: Snapshot, now: datetime) -> list[Violation]:
    found: list[Violation] = []
    if plan.world_id != snap.world_id:
        found.append(Violation(BINDING, "WORLD_MISMATCH"))
    if plan.snapshot_revision != snap.revision:
        found.append(Violation(BINDING, "SNAPSHOT_REVISION_MISMATCH"))
    if plan.snapshot_generated_at != snap.generated_at:
        found.append(Violation(BINDING, "SNAPSHOT_TIME_MISMATCH"))
    if plan.base_schedule_version != snap.schedule_version:
        found.append(Violation(BINDING, "SCHEDULE_VERSION_MISMATCH"))
    if snap.freshness_status != "FRESH":
        found.append(Violation(FRESHNESS, "SNAPSHOT_NOT_FRESH"))
    if now >= snap.valid_until:
        found.append(Violation(FRESHNESS, "SNAPSHOT_EXPIRED"))
    if now < snap.generated_at:
        found.append(Violation(FRESHNESS, "SNAPSHOT_FROM_FUTURE"))
    if now >= plan.valid_until:
        found.append(Violation(FRESHNESS, "PLAN_EXPIRED"))
    if now < plan.generated_at:
        found.append(Violation(FRESHNESS, "PLAN_FROM_FUTURE"))
    if plan.generator_id == VALIDATOR_ID:
        found.append(Violation(INDEPENDENCE, "SELF_VALIDATION"))
    if not plan.candidates:
        found.append(Violation(PLAN, "NO_CANDIDATES"))
    elif all(c.candidate_id != plan.recommended_candidate_id for c in plan.candidates):
        found.append(Violation(PLAN, "RECOMMENDED_CANDIDATE_UNKNOWN"))
    return found


def _assignment_violations(
    item: Assignment, candidate: Candidate, snap: Snapshot
) -> list[Violation]:
    found: list[Violation] = []
    who = item.assignment_id
    if not item.start_at < item.end_at:
        found.append(Violation(PLAN, "INTERVAL_INVALID", who))
    if item.start_at < candidate.horizon_start or item.end_at > candidate.horizon_end:
        found.append(Violation(PLAN, "OUTSIDE_HORIZON", who))
    lot = snap.lots.get(item.lot_id)
    if lot is None:
        found.append(Violation(BINDING, "LOT_UNKNOWN", who))
    else:
        if lot.revision != item.lot_revision:
            found.append(Violation(BINDING, "LOT_REVISION_STALE", who))
        if (lot.route_id, lot.visit_id) != (item.route_id, item.visit_id):
            found.append(
                Violation(Constraint.ROUTE_PRECEDENCE, "ROUTE_STEP_UNVERIFIED", who)
            )
    unit = snap.equipment.get(item.equipment_id)
    if unit is None:
        found.append(Violation(BINDING, "EQUIPMENT_UNKNOWN", who))
        return found
    if unit.revision != item.equipment_revision:
        found.append(Violation(BINDING, "EQUIPMENT_REVISION_STALE", who))
    if lot is not None and item.equipment_id not in lot.eligible_equipment_ids:
        found.append(Violation(Constraint.ELIGIBILITY, "EQUIPMENT_NOT_ELIGIBLE", who))
    if unit.maintenance_state in _UNAVAILABLE:
        found.append(
            Violation(Constraint.MAINTENANCE_CONFLICT, "EQUIPMENT_UNAVAILABLE", who)
        )
    elif unit.maintenance_state == "PLANNED_MAINTENANCE":
        found.append(
            Violation(
                Constraint.MAINTENANCE_CONFLICT, "MAINTENANCE_WINDOW_UNKNOWN", who
            )
        )
    return found


def _overlaps(first: Assignment, second: Assignment) -> bool:
    return first.start_at < second.end_at and second.start_at < first.end_at


def _structure_violations(candidate: Candidate) -> list[Violation]:
    found: list[Violation] = []
    seen: set[str] = set()
    by_equipment: dict[str, list[Assignment]] = defaultdict(list)
    by_lot: dict[str, list[Assignment]] = defaultdict(list)
    for item in candidate.assignments:
        if item.assignment_id in seen:
            found.append(Violation(PLAN, "ASSIGNMENT_ID_DUPLICATE", item.assignment_id))
        seen.add(item.assignment_id)
        by_equipment[item.equipment_id].append(item)
        by_lot[item.lot_id].append(item)
    for group in by_equipment.values():
        for index, first in enumerate(group):
            for second in group[index + 1 :]:
                one_batch = (
                    first.batch_id is not None and first.batch_id == second.batch_id
                )
                if _overlaps(first, second) and not one_batch:
                    found.append(
                        Violation(
                            Constraint.OVERLAPPING_ASSIGNMENTS,
                            "EQUIPMENT_OVERLAP",
                            second.assignment_id,
                        )
                    )
    for group in by_lot.values():
        for index, first in enumerate(group):
            for second in group[index + 1 :]:
                if (first.route_id, first.visit_id) == (
                    second.route_id,
                    second.visit_id,
                ):
                    found.append(
                        Violation(
                            Constraint.ROUTE_PRECEDENCE,
                            "LOT_STEP_ASSIGNED_TWICE",
                            second.assignment_id,
                        )
                    )
                if _overlaps(first, second):
                    found.append(
                        Violation(
                            Constraint.OVERLAPPING_ASSIGNMENTS,
                            "LOT_OVERLAP",
                            second.assignment_id,
                        )
                    )
    if not candidate.horizon_start < candidate.horizon_end:
        found.append(Violation(PLAN, "HORIZON_INVALID", candidate.candidate_id))
    return found


def _candidate_report(candidate: Candidate, snap: Snapshot) -> CandidateReport:
    found = _structure_violations(candidate)
    for item in candidate.assignments:
        found.extend(_assignment_violations(item, candidate, snap))
    violations = tuple(found)
    return CandidateReport(candidate.candidate_id, _verdict(violations), violations)


def validate(plan: object, snapshot: object, *, now: object) -> ValidationReport:
    """Judge ``plan`` against ``snapshot`` at the UTC instant ``now``; never raises."""
    if not isinstance(now, datetime) or now.utcoffset() != timedelta(0):
        return _rejected("CLOCK_INVALID")
    try:
        snap = read_snapshot(snapshot)
    except Malformed as error:
        return _rejected("SNAPSHOT_MALFORMED", str(error), now)
    try:
        parsed = read_plan(plan)
    except Malformed as error:
        return _rejected("PLAN_MALFORMED", str(error), now)
    shared = tuple(_plan_violations(parsed, snap, now))
    candidates = tuple(_candidate_report(c, snap) for c in parsed.candidates)
    status = _verdict(shared + tuple(v for c in candidates for v in c.violations))
    return ValidationReport(
        status=status,
        validator_id=VALIDATOR_ID,
        validator_version=VALIDATOR_VERSION,
        checked_at=now,
        world_id=parsed.world_id,
        snapshot_revision=parsed.snapshot_revision,
        plan_id=parsed.plan_id,
        plan_content_digest=parsed.content_digest,
        recommended_candidate_id=parsed.recommended_candidate_id,
        plan_violations=shared,
        candidates=candidates,
        unverified=unverified(),
    )
