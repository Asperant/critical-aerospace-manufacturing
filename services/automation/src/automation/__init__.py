"""Automation pre-execution revalidation, command identity and outcomes.

WP-AUTO-003 (revalidation, identity) and WP-AUTO-005 (outcomes, effect verification).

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
    "ActionBinding",
    "AutomationOutcome",
    "ApprovalFact",
    "Capability",
    "CoreEffectFact",
    "Decision",
    "EffectPorts",
    "EffectRequest",
    "GuardedSubmitter",
    "OutcomeReason",
    "OutcomeState",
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
    "TwinEffectFact",
    "ValidationFact",
    "VerificationPolicy",
    "capabilities",
    "classify",
    "revalidate",
    "revalidation_activity",
    "verify_effect",
]
