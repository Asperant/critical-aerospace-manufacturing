"""Server-owned RCA task policy and production caller composition."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cap_service_auth import ActorContextVerifier, ServiceTokenVerifier
from jsonschema import Draft202012Validator

from .application import AgentRunStore, RcaInvocationApplication
from .orchestrator import (
    AgentBudgetProfile,
    AgentState,
    AgentTaskPolicy,
    DeterministicOrchestrator,
)
from .rag.application_caller import RcaDocumentaryContextSource, RcaProviderCaller
from .rca_invocation import (
    BoundRcaInvocationHandler,
    OperationalContextSource,
    WorldKindResolver,
)
from .tool_authorization import RequestScopedRunGrantBroker

RCA_TASK_TYPE = "ROOT_CAUSE_ANALYSIS"
RCA_TOOL_POLICY_VERSION = "rca-run-tool-policy-v2"
RCA_ALLOWED_TOOL_IDS = frozenset(
    {
        "core.order.read",
        "twin.scheduling_snapshot.read",
        "sim.recovery.counterfactual",
    }
)
RCA_PHASES = (
    AgentState.EVIDENCE_GATHERING,
    AgentState.EVIDENCE_NORMALIZATION,
    AgentState.HYPOTHESIS_GENERATION,
    AgentState.COUNTER_EVIDENCE_SEARCH,
    AgentState.VERIFICATION,
    AgentState.RECOMMENDATION_GENERATION,
)


def rca_task_policy(repo_root: Path) -> AgentTaskPolicy:
    """Load the exact v2 assessment contract into the fixed RCA phase policy."""
    schema_path = (
        repo_root
        / "services/ai-intelligence/contracts/v2/root-cause-assessment.v2.schema.json"
    )
    try:
        schema: dict[str, Any] = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ValueError("RCA_V2_OUTPUT_SCHEMA_UNAVAILABLE") from None
    return AgentTaskPolicy(
        task_type=RCA_TASK_TYPE,
        phases=RCA_PHASES,
        output_schema=schema,
        required_tool_phases=frozenset(
            {AgentState.EVIDENCE_GATHERING, AgentState.COUNTER_EVIDENCE_SEARCH}
        ),
        require_counter_evidence=True,
    )


def compose_rca_provider_caller(
    *,
    repo_root: Path,
    context_source: RcaDocumentaryContextSource,
    orchestrator: DeterministicOrchestrator,
    budget: AgentBudgetProfile,
) -> RcaProviderCaller:
    """Compose the rights-bound retrieval caller with fixed RCA policy.

    ``context_source`` must be the production source bound to an approved exact
    RetrievalProfile and canonical corpus registry. The orchestrator must use
    the production authenticated tool registry and configured AgentProvider.
    Both are mandatory; this function has no fixture or in-process fallback.
    """
    return RcaProviderCaller(
        context_source=context_source,
        orchestrator=orchestrator,
        task_policy=rca_task_policy(repo_root),
        budget=budget,
    )


def compose_bound_rca_handler(
    *,
    caller: RcaProviderCaller,
    grant_broker: RequestScopedRunGrantBroker,
    resolve_operational_context: OperationalContextSource,
    resolve_world_kind: WorldKindResolver,
) -> BoundRcaInvocationHandler:
    """Bind one server-owned tool allowlist to authenticated RCA invocations."""
    return BoundRcaInvocationHandler(
        caller=caller,
        grant_broker=grant_broker,
        resolve_operational_context=resolve_operational_context,
        resolve_world_kind=resolve_world_kind,
        allowed_tool_ids=RCA_ALLOWED_TOOL_IDS,
        tool_policy_version=RCA_TOOL_POLICY_VERSION,
    )


def compose_rca_application(
    *,
    repo_root: Path,
    service_verifier: ServiceTokenVerifier,
    actor_verifier: ActorContextVerifier,
    store: AgentRunStore,
    request_validator: Draft202012Validator,
    context_source: RcaDocumentaryContextSource,
    orchestrator: DeterministicOrchestrator,
    budget: AgentBudgetProfile,
    grant_broker: RequestScopedRunGrantBroker,
    resolve_operational_context: OperationalContextSource,
    resolve_world_kind: WorldKindResolver,
) -> RcaInvocationApplication:
    """Compose a complete authenticated RCA v2 application from live ports."""
    caller = compose_rca_provider_caller(
        repo_root=repo_root,
        context_source=context_source,
        orchestrator=orchestrator,
        budget=budget,
    )
    handler = compose_bound_rca_handler(
        caller=caller,
        grant_broker=grant_broker,
        resolve_operational_context=resolve_operational_context,
        resolve_world_kind=resolve_world_kind,
    )
    return RcaInvocationApplication(
        service_verifier=service_verifier,
        actor_verifier=actor_verifier,
        store=store,
        request_validator=request_validator,
        handler=handler,
    )


__all__ = [
    "RCA_ALLOWED_TOOL_IDS",
    "RCA_PHASES",
    "RCA_TASK_TYPE",
    "RCA_TOOL_POLICY_VERSION",
    "compose_bound_rca_handler",
    "compose_rca_application",
    "compose_rca_provider_caller",
    "rca_task_policy",
]
