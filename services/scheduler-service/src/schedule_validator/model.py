"""Result types and the constraint coverage of the independent schedule validator.

The canonical constraint list is the one in docs/02 ("The Independent ScheduleValidator").
Each constraint states how much of it the published inputs can support today, and what
is missing. A verdict of ``VALID`` is only possible when nothing is unverified, so a
partial checker can never certify full feasibility.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

VALIDATOR_ID = "schedule-validator"
VALIDATOR_VERSION = "1"
PLAN_DIGEST_INTEGRITY = "PLAN_DIGEST_INTEGRITY"


class Status(StrEnum):
    INVALID = "INVALID"  # a violation was found, or an input could not be read safely
    INCOMPLETE = "INCOMPLETE"  # no violation in what could be checked; not feasibility
    VALID = "VALID"  # every canonical constraint checked and satisfied


class Constraint(StrEnum):
    ROUTE_PRECEDENCE = "ROUTE_PRECEDENCE"
    OVERLAPPING_ASSIGNMENTS = "OVERLAPPING_ASSIGNMENTS"
    MACHINE_CAPACITY = "MACHINE_CAPACITY"
    CAPABILITY = "CAPABILITY"
    ELIGIBILITY = "ELIGIBILITY"
    MAINTENANCE_CONFLICT = "MAINTENANCE_CONFLICT"
    ACTIVE_HOLDS = "ACTIVE_HOLDS"
    BATCH_CAPACITY = "BATCH_CAPACITY"
    BATCH_COMPATIBILITY = "BATCH_COMPATIBILITY"
    ROUTE_REWORK_VALIDITY = "ROUTE_REWORK_VALIDITY"


class Coverage(StrEnum):
    CHECKED = "CHECKED"
    PARTIAL = "PARTIAL"
    NOT_CHECKABLE = "NOT_CHECKABLE"


# What the published ``core.scheduling-snapshot.v1`` and ``scheduler.recovery-plan.v1``
# carry, per constraint. The snapshot has, per lot, only the current route position,
# the eligible equipment ids and the lot revision; per equipment only a revision and a
# maintenance state. Anything else is a missing producer field, never assumed.
COVERAGE: dict[Constraint, tuple[Coverage, str]] = {
    Constraint.ELIGIBILITY: (Coverage.CHECKED, "lot.eligible_equipment_ids"),
    Constraint.OVERLAPPING_ASSIGNMENTS: (
        Coverage.PARTIAL,
        "only against the other assignments of the same candidate; running "
        "executions and the active schedule are not in the snapshot",
    ),
    Constraint.ROUTE_PRECEDENCE: (
        Coverage.PARTIAL,
        "only the lot's current route position is published; later steps and their "
        "order cannot be verified",
    ),
    Constraint.MAINTENANCE_CONFLICT: (
        Coverage.PARTIAL,
        "only equipment.maintenance_state is published; planned maintenance windows "
        "are not",
    ),
    Constraint.CAPABILITY: (
        Coverage.NOT_CHECKABLE,
        "equipment capability per operation class is not published beyond eligibility",
    ),
    Constraint.MACHINE_CAPACITY: (
        Coverage.NOT_CHECKABLE,
        "equipment capacity is not published",
    ),
    Constraint.ACTIVE_HOLDS: (
        Coverage.NOT_CHECKABLE,
        "active MaterialHold state per lot is not published (SCH-INV-05)",
    ),
    Constraint.BATCH_CAPACITY: (
        Coverage.NOT_CHECKABLE,
        "batch size limits are not published",
    ),
    Constraint.BATCH_COMPATIBILITY: (
        Coverage.NOT_CHECKABLE,
        "batch compatibility rules are not published",
    ),
    Constraint.ROUTE_REWORK_VALIDITY: (
        Coverage.NOT_CHECKABLE,
        "rework directives and route legality beyond the current position are not "
        "published (SCH-INV-06)",
    ),
}


def unverified() -> tuple[str, ...]:
    """Everything this validator cannot establish, always stated with the verdict.

    ``content_digest`` binds a plan but its algorithm is not part of the published
    contract, so the digest is echoed and never recomputed.
    """
    open_constraints = tuple(
        c.value for c, (cov, _) in COVERAGE.items() if cov is not Coverage.CHECKED
    )
    return (*open_constraints, PLAN_DIGEST_INTEGRITY)


@dataclass(frozen=True)
class Violation:
    """One finding: stable codes and identifiers only, never a payload value."""

    scope: str  # a Constraint value, BINDING, FRESHNESS, INDEPENDENCE, PLAN or INPUT
    code: str
    subject: str | None = None  # an assignment, lot, equipment or candidate id


@dataclass(frozen=True)
class CandidateReport:
    candidate_id: str
    status: Status
    violations: tuple[Violation, ...]


@dataclass(frozen=True)
class ValidationReport:
    """The validator's own verdict; the producer's ``validation_result`` is never read."""

    status: Status
    validator_id: str
    validator_version: str
    checked_at: datetime | None
    world_id: str | None
    snapshot_revision: str | None
    plan_id: str | None
    plan_content_digest: str | None
    recommended_candidate_id: str | None
    plan_violations: tuple[Violation, ...]
    candidates: tuple[CandidateReport, ...]
    unverified: tuple[str, ...]

    @property
    def violations(self) -> tuple[Violation, ...]:
        found = list(self.plan_violations)
        for candidate in self.candidates:
            found.extend(candidate.violations)
        return tuple(found)
