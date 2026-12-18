"""Independent schedule validator (WP-VALID-001, FR-SCH-005).

Separate code from the planner: it imports nothing from ``manufacturing_scheduler``,
Core or Automation, reads the published wire shapes itself, and never reads the
producer's own validation report. ``validate`` is the single entry point.
"""

from schedule_validator.model import (
    COVERAGE,
    VALIDATOR_ID,
    VALIDATOR_VERSION,
    CandidateReport,
    Constraint,
    Coverage,
    Status,
    ValidationReport,
    Violation,
    unverified,
)
from schedule_validator.validator import validate

__all__ = [
    "COVERAGE",
    "VALIDATOR_ID",
    "VALIDATOR_VERSION",
    "CandidateReport",
    "Constraint",
    "Coverage",
    "Status",
    "ValidationReport",
    "Violation",
    "unverified",
    "validate",
]
