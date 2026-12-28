from __future__ import annotations

import asyncio
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from ai_intelligence.behavior import AIBehaviorBundle, ProviderIdentity, ProviderMode
from ai_intelligence.orchestrator import (
    AgentBudgetProfile,
    AgentRunRequest,
    AgentState,
    AgentTaskPolicy,
    DeterministicOrchestrator,
    ProviderRequest,
)
from ai_intelligence.provider_pool import (
    ProviderPoolCandidate,
    ProviderPoolUnavailable,
    QuotaAwareRunProviderSelector,
)
from ai_intelligence.tool_registry import (
    ActorContext,
    ToolContext,
    ToolRegistry,
    WorldKind,
)

ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class _IdentityProvider:
    identity: ProviderIdentity


@dataclass
class _CandidateProvider:
    llm_provider: _IdentityProvider
    behavior_bundle: AIBehaviorBundle
    estimate: int
    estimates: list[ProviderRequest]

    def estimate_input_tokens(self, request: ProviderRequest) -> int:
        self.estimates.append(request)
        return self.estimate


def _candidate_provider(model_id: str, estimate: int = 12) -> _CandidateProvider:
    identity = ProviderIdentity(
        provider_id="test-provider",
        model_id=model_id,
        mode=ProviderMode.REMOTE,
        provider_version="test-v1",
        model_revision=None,
    )
    return _CandidateProvider(
        llm_provider=_IdentityProvider(identity),
        behavior_bundle=AIBehaviorBundle(
            provider=identity,
            prompt_version="prompt-v1",
            toolset_version="tools-v1",
            retrieval_config_version=None,
            agent_config_version="agent-v1",
            runtime_config_version="runtime-v1",
            policy_guardrail_version="guard-v1",
        ),
        estimate=estimate,
        estimates=[],
    )


def _request() -> AgentRunRequest:
    run_id = str(uuid4())
    return AgentRunRequest(
        agent_run_id=run_id,
        tool_context=ToolContext(
            world_id="synthetic-world",
            world_kind=WorldKind.WHAT_IF,
            task_type="SYNTHETIC_PROVIDER_POOL_TEST",
            allowed_tool_ids=frozenset(),
            actor_context=ActorContext(
                initiated_by="operator:test",
                service_identity="ai-intelligence:test",
                delegated_actor="operator:test",
                correlation_id="correlation:test",
                agent_run_id=run_id,
            ),
        ),
        input_context={"synthetic": True},
    )


def _policy() -> AgentTaskPolicy:
    return AgentTaskPolicy(
        task_type="SYNTHETIC_PROVIDER_POOL_TEST",
        phases=(AgentState.EVIDENCE_GATHERING, AgentState.VERIFICATION),
        output_schema={
            "type": "object",
            "required": ["ok"],
            "properties": {"ok": {"type": "boolean"}},
            "additionalProperties": False,
        },
        required_tool_phases=frozenset(),
        require_counter_evidence=False,
    )


def _budget() -> AgentBudgetProfile:
    return AgentBudgetProfile(
        max_wall_time_seconds=15,
        max_llm_calls=8,
        max_tool_calls=0,
        max_calls_per_tool=1,
        max_parallel_tools=1,
        max_retries=0,
        max_input_tokens=4096,
        max_output_tokens=48,
        context_budget_tokens=4096,
        cost_budget=Decimal("0"),
        cost_unit="USD",
        max_async_jobs=0,
    )


def test_selector_prefers_gemini_then_falls_back_to_groq_by_quota() -> None:
    gemini = _candidate_provider("gemini-3.5-flash-lite")
    groq = _candidate_provider("llama-3.3-70b-versatile")
    selector = QuotaAwareRunProviderSelector(
        (
            ProviderPoolCandidate(gemini, lambda tokens: 0 if tokens == 60 else 99),
            ProviderPoolCandidate(groq, lambda _tokens: 0),
        )
    )

    selected = selector.select(_request(), _policy(), _budget())

    assert selected is gemini
    assert len(gemini.estimates) == 1
    assert len(groq.estimates) == 0
    assert gemini.estimates[0].phase is AgentState.EVIDENCE_GATHERING

    # The same configured order chooses Groq only when Gemini has no free quota.
    gemini.estimates.clear()
    selected = QuotaAwareRunProviderSelector(
        (
            ProviderPoolCandidate(gemini, lambda _tokens: 1, max_wait_seconds=0),
            ProviderPoolCandidate(groq, lambda _tokens: 0),
        )
    ).select(_request(), _policy(), _budget())
    assert selected is groq
    assert len(gemini.estimates) == 1
    assert len(groq.estimates) == 1


def test_selector_fails_closed_when_all_routes_are_unavailable() -> None:
    provider = _candidate_provider("model-a")
    selector = QuotaAwareRunProviderSelector(
        (ProviderPoolCandidate(provider, lambda _tokens: 1, max_wait_seconds=0),)
    )

    with pytest.raises(ProviderPoolUnavailable) as error:
        selector.select(_request(), _policy(), _budget())

    assert error.value.code == "PROVIDER_POOL_UNAVAILABLE"


def test_selector_rejects_duplicate_provider_model_identity() -> None:
    provider_a = _candidate_provider("model-a")
    provider_b = _candidate_provider("model-a")

    with pytest.raises(ValueError, match="unique"):
        QuotaAwareRunProviderSelector(
            (
                ProviderPoolCandidate(provider_a, lambda _tokens: 0),
                ProviderPoolCandidate(provider_b, lambda _tokens: 0),
            )
        )


def test_orchestrator_fails_closed_when_no_candidate_has_free_quota() -> None:
    candidate_provider = _candidate_provider("model-a")
    selector = QuotaAwareRunProviderSelector(
        (
            ProviderPoolCandidate(
                candidate_provider,
                lambda _tokens: 60,
                max_wait_seconds=0,
            ),
        )
    )
    registry = ToolRegistry.load(ROOT, authorizer=lambda _definition, _context: True)
    orchestrator = DeterministicOrchestrator(
        registry,
        candidate_provider,
        run_authorizer=lambda _request: True,
        provider_selector=selector,
    )

    result = asyncio.run(orchestrator.execute(_request(), _policy(), _budget()))

    assert result.failure_code == "PROVIDER_POOL_UNAVAILABLE"
    assert result.output is None
