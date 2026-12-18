from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from ai_intelligence.baseline import TriageObservation, TriageRequest, TriageSignal
from ai_intelligence.orchestrator import (
    AgentBudgetProfile,
    AgentRunRequest,
    AgentState,
    AgentTaskPolicy,
    DeterministicOrchestrator,
    ReferenceConstraint,
    TerminalOutcome,
)
from ai_intelligence.tool_registry import (
    ActorContext,
    ToolContext,
    ToolRegistry,
    WorldKind,
)

ROOT = Path(__file__).parents[3]


class NoProviderCalls:
    def estimate_input_tokens(self, _request):
        raise AssertionError("deterministic triage must not estimate model tokens")

    async def generate(self, *_args, **_kwargs):
        raise AssertionError("deterministic triage must not call a provider")


def run_request(*, case_id: str = "CASE-1") -> AgentRunRequest:
    run_id = str(uuid4())
    return AgentRunRequest(
        agent_run_id=run_id,
        tool_context=ToolContext(
            world_id="primary",
            world_kind=WorldKind.PRIMARY,
            task_type="SIGNAL_TRIAGE",
            allowed_tool_ids=frozenset(),
            actor_context=ActorContext(
                initiated_by="operator:test",
                service_identity="ai-intelligence:test",
                delegated_actor=None,
                correlation_id="triage-test",
                agent_run_id=run_id,
            ),
        ),
        input_context={"case_id": case_id},
    )


def profile() -> AgentBudgetProfile:
    return AgentBudgetProfile(
        max_wall_time_seconds=5,
        max_llm_calls=2,
        max_tool_calls=0,
        max_calls_per_tool=1,
        max_parallel_tools=1,
        max_retries=0,
        max_input_tokens=0,
        max_output_tokens=0,
        context_budget_tokens=1,
        cost_budget=Decimal("0"),
        cost_unit="test-token",
        max_async_jobs=0,
    )


def policy(*, schema=None, phases=(AgentState.EVIDENCE_NORMALIZATION,)):
    return AgentTaskPolicy(
        task_type="SIGNAL_TRIAGE",
        phases=phases,
        output_schema=schema
        or {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "additionalProperties": False,
            "required": [
                "case_id",
                "status",
                "reason_code",
                "evidence_ids",
                "behavior_mode",
                "behavior_version",
            ],
            "properties": {
                "case_id": {"type": "string"},
                "status": {
                    "enum": [
                        "REVIEW_REQUIRED",
                        "NO_ANOMALY_OBSERVED",
                        "INSUFFICIENT_EVIDENCE",
                    ]
                },
                "reason_code": {"type": "string"},
                "evidence_ids": {"type": "array", "items": {"type": "string"}},
                "behavior_mode": {"const": "DETERMINISTIC_NON_LLM"},
                "behavior_version": {"type": "string"},
            },
        },
        reference_constraints=(
            ReferenceConstraint(
                path=("evidence_ids",), allowed_values=frozenset({"EV-1"})
            ),
        ),
    )


def registry() -> ToolRegistry:
    return ToolRegistry.load(ROOT, authorizer=lambda _definition, _context: True)


def test_baseline_runs_through_trusted_orchestrator_gates_without_llm_or_tools() -> (
    None
):
    orchestrator = DeterministicOrchestrator(
        registry(), NoProviderCalls(), lambda _r: True
    )
    result = asyncio.run(
        orchestrator.execute_deterministic_triage(
            run_request(),
            policy(),
            profile(),
            TriageRequest(
                "CASE-1", (TriageObservation("EV-1", TriageSignal.ANOMALOUS),)
            ),
        )
    )
    assert result.outcome is TerminalOutcome.COMPLETED
    assert result.output is not None
    assert result.output["status"] == "REVIEW_REQUIRED"
    assert result.output["evidence_ids"] == ["EV-1"]
    assert result.output["behavior_mode"] == "DETERMINISTIC_NON_LLM"
    assert result.usage.llm_calls == 0
    assert result.usage.tool_calls == 0
    assert result.tool_trace == ()


def test_baseline_fails_closed_on_context_schema_or_rca_policy_mismatch() -> None:
    orchestrator = DeterministicOrchestrator(
        registry(), NoProviderCalls(), lambda _r: True
    )
    triage = TriageRequest("CASE-1", (TriageObservation("EV-1", TriageSignal.NORMAL),))
    wrong_case = asyncio.run(
        orchestrator.execute_deterministic_triage(
            run_request(case_id="CASE-2"), policy(), profile(), triage
        )
    )
    assert wrong_case.failure_code == "BASELINE_CASE_CONTEXT_MISMATCH"
    invalid_schema = policy(schema={"type": "object", "required": ["never_present"]})
    invalid = asyncio.run(
        orchestrator.execute_deterministic_triage(
            run_request(), invalid_schema, profile(), triage
        )
    )
    assert invalid.failure_code == "STRUCTURED_OUTPUT_INVALID"
    rca_policy = policy(phases=(AgentState.HYPOTHESIS_GENERATION,))
    unsupported = asyncio.run(
        orchestrator.execute_deterministic_triage(
            run_request(), rca_policy, profile(), triage
        )
    )
    assert unsupported.failure_code == "BASELINE_TASK_POLICY_UNSUPPORTED"
