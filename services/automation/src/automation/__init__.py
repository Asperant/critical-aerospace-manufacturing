"""Automation pre-execution revalidation, command identity, action gate and outcomes.

WP-AUTO-003 (revalidation, identity), WP-AUTO-004 (ActionCatalog, authorization
gate) and WP-AUTO-005 (outcomes, effect verification). An importable activity
boundary, not a running service, workflow or endpoint.
"""

from automation.catalog import DEFAULT_CATALOG, ActionCatalog, CatalogEntry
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
from automation.outcome import (
    AutomationOutcome,
    CoreEffectFact,
    EffectPorts,
    EffectRequest,
    OutcomeReason,
    OutcomeState,
    TwinEffectFact,
    VerificationPolicy,
    classify,
    verify_effect,
)
from automation.revalidation import Ports, revalidate, revalidation_activity
from automation.submission import GuardedSubmitter, ReconciliationPort, Submission

__all__ = [
    "DEFAULT_CATALOG",
    "ActionBinding",
    "ActionCatalog",
    "ActionGate",
    "ApprovalFact",
    "AutomationOutcome",
    "Capability",
    "CatalogEntry",
    "CoreEffectFact",
    "Decision",
    "EffectPorts",
    "EffectRequest",
    "Eligibility",
    "EligibilityDecision",
    "EligibilityReason",
    "GateDecision",
    "GatePolicyPort",
    "GateReason",
    "GateStatus",
    "GuardedSubmitter",
    "OutcomeReason",
    "OutcomeState",
    "PlanIntegrityPort",
    "PlanSchema",
    "PlanValidationFact",
    "PlanValidationPort",
    "PolicyContext",
    "PolicyContextPort",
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
    "TwinEffectFact",
    "ValidationFact",
    "VerificationPolicy",
    "capabilities",
    "classify",
    "decide_eligibility",
    "revalidate",
    "revalidation_activity",
    "verify_effect",
]
