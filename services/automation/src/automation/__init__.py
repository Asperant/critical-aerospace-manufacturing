"""Automation pre-execution revalidation, command identity and action gate.

WP-AUTO-003 (revalidation, identity) and WP-AUTO-004 (ActionCatalog, authorization
gate). An importable activity boundary, not a running service, workflow or endpoint.
"""

from automation.catalog import DEFAULT_CATALOG, ActionCatalog, CatalogEntry
from automation.diagnostics import Capability, capabilities
from automation.gate import (
    ActionGate,
    GateDecision,
    GatePolicyPort,
    GateReason,
    GateStatus,
    PolicyContext,
    PolicyContextPort,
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
    "DEFAULT_CATALOG",
    "ActionBinding",
    "ActionCatalog",
    "ActionGate",
    "ApprovalFact",
    "Capability",
    "CatalogEntry",
    "Decision",
    "GateDecision",
    "GatePolicyPort",
    "GateReason",
    "GateStatus",
    "GuardedSubmitter",
    "PolicyContext",
    "PolicyContextPort",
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
