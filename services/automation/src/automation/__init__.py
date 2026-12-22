"""Automation pre-execution revalidation, command identity, action gate and outcomes.

WP-AUTO-003 (revalidation, identity), WP-AUTO-004 (ActionCatalog, authorization
gate), WP-AUTO-005 (outcomes, effect verification) and the WP-AUTO-001 workflow
design. Importable activity boundaries, not a running service, durable workflow or
endpoint.
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from automation.activities import (
        GuardActivities,
        build_production_guard_activities,
    )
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
        Submission,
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
    from automation.policy_context_runtime import build_trusted_dispatch_policy_context
    from automation.revalidation import Ports, revalidate, revalidation_activity
    from automation.submission import GuardedSubmitter, ReconciliationPort
    from automation.trusted_policy_context import (
        CoreDispatchFacts,
        DispatchFactPorts,
        PolicyDispatchFacts,
        ScheduleDispatchFacts,
        SimulatorDispatchFacts,
        TrustedDispatchPolicyContext,
        ValidationDispatchFacts,
    )
    from automation.workflow import (
        ApprovalRequester,
        Signal,
        SignalKind,
        SubmitReport,
        WaitReason,
        WorkflowActivities,
        WorkflowEndReason,
        WorkflowResult,
        WorkflowRuntime,
        WorkflowState,
        run_protected_action,
    )

# Public names load on first use: a workflow importing one submodule must not load
# the guard, the policy or the contract registry.
_EXPORTS = {
    "ActionBinding": "model",
    "ActionCatalog": "catalog",
    "ActionGate": "gate",
    "ApprovalFact": "model",
    "ApprovalRequester": "workflow",
    "AutomationOutcome": "outcome",
    "Capability": "diagnostics",
    "CatalogEntry": "catalog",
    "CoreDispatchFacts": "trusted_policy_context",
    "CoreEffectFact": "outcome",
    "DEFAULT_CATALOG": "catalog",
    "Decision": "model",
    "EffectPorts": "outcome",
    "EffectRequest": "outcome",
    "DispatchFactPorts": "trusted_policy_context",
    "Eligibility": "eligibility",
    "EligibilityDecision": "eligibility",
    "EligibilityReason": "eligibility",
    "GateDecision": "gate",
    "GatePolicyPort": "gate",
    "GateReason": "gate",
    "GateStatus": "gate",
    "GuardActivities": "activities",
    "GuardedSubmitter": "submission",
    "OutcomeReason": "outcome",
    "OutcomeState": "outcome",
    "PlanIntegrityPort": "eligibility",
    "PlanSchema": "eligibility",
    "PlanValidationFact": "eligibility",
    "PlanValidationPort": "eligibility",
    "PolicyContext": "gate",
    "PolicyContextPort": "gate",
    "PolicyDispatchFacts": "trusted_policy_context",
    "PolicyFact": "model",
    "Ports": "revalidation",
    "Reason": "model",
    "ReconciliationFact": "model",
    "ReconciliationPort": "submission",
    "RecoveryPlanSchema": "eligibility",
    "ScheduleDispatchFacts": "trusted_policy_context",
    "SimulatorDispatchFacts": "trusted_policy_context",
    "Signal": "workflow",
    "SignalKind": "workflow",
    "StateFact": "model",
    "Status": "model",
    "Submission": "model",
    "SubmitOutcome": "model",
    "SubmitReport": "workflow",
    "SubmitStatus": "model",
    "TwinEffectFact": "outcome",
    "TrustedDispatchPolicyContext": "trusted_policy_context",
    "ValidationFact": "model",
    "ValidationDispatchFacts": "trusted_policy_context",
    "VerificationPolicy": "outcome",
    "WaitReason": "workflow",
    "WorkflowActivities": "workflow",
    "WorkflowEndReason": "workflow",
    "WorkflowResult": "workflow",
    "WorkflowRuntime": "workflow",
    "WorkflowState": "workflow",
    "build_trusted_dispatch_policy_context": "policy_context_runtime",
    "build_production_guard_activities": "activities",
    "capabilities": "diagnostics",
    "classify": "outcome",
    "decide_eligibility": "eligibility",
    "revalidate": "revalidation",
    "revalidation_activity": "revalidation",
    "run_protected_action": "workflow",
    "verify_effect": "outcome",
}


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'automation' has no attribute {name!r}")
    value = getattr(import_module(f"automation.{module}"), name)
    globals()[name] = value
    return value


__all__ = [
    "DEFAULT_CATALOG",
    "ActionBinding",
    "ActionCatalog",
    "ActionGate",
    "ApprovalFact",
    "ApprovalRequester",
    "AutomationOutcome",
    "Capability",
    "CatalogEntry",
    "CoreEffectFact",
    "CoreDispatchFacts",
    "Decision",
    "EffectPorts",
    "EffectRequest",
    "DispatchFactPorts",
    "Eligibility",
    "EligibilityDecision",
    "EligibilityReason",
    "GateDecision",
    "GatePolicyPort",
    "GateReason",
    "GateStatus",
    "GuardActivities",
    "GuardedSubmitter",
    "OutcomeReason",
    "OutcomeState",
    "PlanIntegrityPort",
    "PlanSchema",
    "PlanValidationFact",
    "PlanValidationPort",
    "PolicyContext",
    "PolicyContextPort",
    "PolicyDispatchFacts",
    "PolicyFact",
    "Ports",
    "Reason",
    "ReconciliationFact",
    "ReconciliationPort",
    "RecoveryPlanSchema",
    "ScheduleDispatchFacts",
    "SimulatorDispatchFacts",
    "Signal",
    "SignalKind",
    "StateFact",
    "Status",
    "Submission",
    "SubmitOutcome",
    "SubmitReport",
    "SubmitStatus",
    "TwinEffectFact",
    "TrustedDispatchPolicyContext",
    "ValidationFact",
    "ValidationDispatchFacts",
    "VerificationPolicy",
    "WaitReason",
    "WorkflowActivities",
    "WorkflowEndReason",
    "WorkflowResult",
    "WorkflowRuntime",
    "WorkflowState",
    "build_trusted_dispatch_policy_context",
    "build_production_guard_activities",
    "capabilities",
    "classify",
    "decide_eligibility",
    "revalidate",
    "revalidation_activity",
    "run_protected_action",
    "verify_effect",
]
