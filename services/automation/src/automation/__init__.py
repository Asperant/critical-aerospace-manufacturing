"""Automation pre-execution revalidation and command identity (WP-AUTO-003).

An importable activity boundary, not a running service, workflow or endpoint.
"""

from automation.diagnostics import Capability, capabilities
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
    "GuardedSubmitter",
    "PolicyFact",
    "Ports",
    "Reason",
    "ReconciliationFact",
    "ReconciliationPort",
    "StateFact",
    "Status",
    "Submission",
    "SubmitOutcome",
    "SubmitStatus",
    "ValidationFact",
    "capabilities",
    "revalidate",
    "revalidation_activity",
]
