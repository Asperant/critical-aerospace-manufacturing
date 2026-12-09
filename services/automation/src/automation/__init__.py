"""Automation pre-execution revalidation and command identity (WP-AUTO-003).

An importable activity boundary, not a running service, workflow or endpoint.
"""

from automation.diagnostics import Capability, capabilities
from automation.eligibility import (
    Eligibility,
    EligibilityDecision,
    EligibilityReason,
    PlanIntegrityPort,
    PlanSchema,
    PlanValidationFact,
    PlanValidationPort,
    RecoveryPlanSchema,
    decide_eligibility,
)
from automation.model import (
    ActionBinding,
    ApprovalFact,
    Decision,
    PolicyFact,
    Reason,
    ReconciliationFact,
    StateFact,
    Status,
    SubmitOutcome,
    SubmitStatus,
    ValidationFact,
)
from automation.revalidation import Ports, revalidate, revalidation_activity
from automation.submission import GuardedSubmitter, ReconciliationPort, Submission

__all__ = [
    "ActionBinding",
    "ApprovalFact",
    "Capability",
    "Decision",
    "Eligibility",
    "EligibilityDecision",
    "EligibilityReason",
    "GuardedSubmitter",
    "PlanIntegrityPort",
    "PlanSchema",
    "PlanValidationFact",
    "PlanValidationPort",
    "PolicyFact",
    "Ports",
    "Reason",
    "ReconciliationFact",
    "ReconciliationPort",
    "RecoveryPlanSchema",
    "StateFact",
    "Status",
    "Submission",
    "SubmitOutcome",
    "SubmitStatus",
    "ValidationFact",
    "capabilities",
    "decide_eligibility",
    "revalidate",
    "revalidation_activity",
]
