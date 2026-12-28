"""Deterministic tests for the WP-AI-001 orchestration control plane."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from ai_intelligence.orchestrator import (
    AgentBudgetProfile,
    AgentRunRequest,
    AgentState,
    AgentTaskPolicy,
    DeterministicOrchestrator,
    ModelUsage,
    ProviderRequest,
    ProviderTurn,
    ReferenceConstraint,
    TerminalOutcome,
    ToolCallRequest,
)
from ai_intelligence.tool_registry import (
    ActorContext,
    ToolContext,
    ToolHandlerResult,
    ToolRegistry,
    ToolResultStatus,
    WorldKind,
)

ROOT = Path(__file__).parents[3]
TASK_TYPE = "ROOT_CAUSE_ANALYSIS"
WORLD_ID = "primary"
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "evidence_ids"],
    "properties": {
        "status": {"type": "string", "enum": ["ABSTAIN"]},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
    },
}
FULL_RCA_PHASES = (
    AgentState.EVIDENCE_GATHERING,
    AgentState.EVIDENCE_NORMALIZATION,
    AgentState.HYPOTHESIS_GENERATION,
    AgentState.COUNTER_EVIDENCE_SEARCH,
    AgentState.VERIFICATION,
    AgentState.RECOMMENDATION_GENERATION,
)


def profile(**overrides: Any) -> AgentBudgetProfile:
    values: dict[str, Any] = {
        "max_wall_time_seconds": 10.0,
        "max_llm_calls": 10,
        "max_tool_calls": 8,
        "max_calls_per_tool": 5,
        "max_parallel_tools": 2,
        "max_retries": 2,
        "max_input_tokens": 50,
        "max_output_tokens": 50,
        "context_budget_tokens": 10,
        "cost_budget": Decimal("1.00"),
        "cost_unit": "test-unit",
        "max_async_jobs": 0,
    }
    values.update(overrides)
    return AgentBudgetProfile(**values)


def task_policy(**overrides: Any) -> AgentTaskPolicy:
    values: dict[str, Any] = {
        "task_type": TASK_TYPE,
        "phases": FULL_RCA_PHASES,
        "output_schema": OUTPUT_SCHEMA,
        "required_tool_phases": frozenset(
            {
                AgentState.EVIDENCE_GATHERING,
                AgentState.COUNTER_EVIDENCE_SEARCH,
            }
        ),
        "require_counter_evidence": True,
        "reference_constraints": (
            ReferenceConstraint(
                path=("evidence_ids",), allowed_values=frozenset({"EVIDENCE-1"})
            ),
        ),
    }
    values.update(overrides)
    return AgentTaskPolicy(**values)


def run_request(*, allowed_tool_ids: frozenset[str] | None = None) -> AgentRunRequest:
    agent_run_id = str(uuid4())
    return AgentRunRequest(
        agent_run_id=agent_run_id,
        tool_context=ToolContext(
            world_id=WORLD_ID,
            world_kind=WorldKind.PRIMARY,
            task_type=TASK_TYPE,
            allowed_tool_ids=allowed_tool_ids or frozenset({"core.order.read"}),
            actor_context=ActorContext(
                initiated_by="operator:fixture",
                service_identity="ai-intelligence:test",
                delegated_actor="operator:fixture",
                correlation_id="correlation:fixture",
                agent_run_id=agent_run_id,
            ),
        ),
        input_context={"request_kind": "bounded RCA"},
    )


class ScriptedProvider:
    def __init__(self, turns: list[ProviderTurn]) -> None:
        self.turns = deque(turns)
        self.requests: list[ProviderRequest] = []

    def estimate_input_tokens(self, request: ProviderRequest) -> int:
        return 1

    async def generate(
        self,
        request: ProviderRequest,
        *,
        max_output_tokens: int,
        remaining_cost: Decimal,
        cost_unit: str,
        timeout_seconds: float,
    ) -> ProviderTurn:
        assert max_output_tokens > 0
        assert remaining_cost >= 0
        assert cost_unit == "test-unit"
        assert timeout_seconds > 0
        self.requests.append(request)
        if not self.turns:
            raise AssertionError("provider called beyond its scripted turns")
        return self.turns.popleft()


def completed_turn(
    *,
    tool_calls: tuple[ToolCallRequest, ...] = (),
    final: bool = False,
    outcome: TerminalOutcome | None = None,
) -> ProviderTurn:
    return ProviderTurn(
        phase_complete=True,
        usage=ModelUsage(1, 1, Decimal("0.01")),
        tool_calls=tool_calls,
        phase_output={"phase_complete": True},
        final_output=(
            {"status": "ABSTAIN", "evidence_ids": ["EVIDENCE-1"]} if final else None
        ),
        requested_outcome=outcome,
    )


def make_orchestrator(provider: ScriptedProvider) -> DeterministicOrchestrator:
    registry = ToolRegistry.load(ROOT, authorizer=lambda _definition, _context: True)
    return DeterministicOrchestrator(
        registry,
        provider,
        run_authorizer=lambda _request: True,
        invocation_id_factory=lambda: str(uuid4()),
    )


def rca_turns() -> list[ProviderTurn]:
    read = ToolCallRequest("core.order.read", {"order_id": "ORDER-001"})
    turns: list[ProviderTurn] = [
        ProviderTurn(
            phase_complete=False,
            usage=ModelUsage(1, 1, Decimal("0.01")),
            tool_calls=(read,),
        )
    ]
    for phase in FULL_RCA_PHASES:
        needs_tool = phase == AgentState.COUNTER_EVIDENCE_SEARCH
        turns.append(
            completed_turn(
                tool_calls=(read,) if needs_tool else (),
                final=phase == FULL_RCA_PHASES[-1],
                outcome=(
                    TerminalOutcome.ROOT_CAUSE_NOT_ESTABLISHED
                    if phase == FULL_RCA_PHASES[-1]
                    else None
                ),
            )
        )
    return turns


def test_full_rca_runs_in_order_with_tool_backed_counter_evidence_and_abstention() -> (
    None
):
    provider = ScriptedProvider(rca_turns())
    result = asyncio.run(
        make_orchestrator(provider).execute(run_request(), task_policy(), profile())
    )

    assert result.outcome is TerminalOutcome.ROOT_CAUSE_NOT_ESTABLISHED
    assert result.failure_code is None
    assert result.output == {
        "status": "ABSTAIN",
        "evidence_ids": ["EVIDENCE-1"],
    }
    assert [event.state for event in result.state_history] == [
        AgentState.CREATED,
        AgentState.AUTHORIZED,
        AgentState.CONTEXT_BOUND,
        AgentState.PLAN_READY,
        *FULL_RCA_PHASES,
        AgentState.OUTPUT_VALIDATION,
        AgentState.COMPLETED,
    ]
    assert len(result.tool_trace) == 2
    assert all(
        trace.status is ToolResultStatus.DEPENDENCY_UNAVAILABLE
        for trace in result.tool_trace
    )
    assert result.tool_trace[0].invocation_id != result.tool_trace[1].invocation_id
    assert result.usage.llm_calls == len(FULL_RCA_PHASES) + 1
    assert result.usage.tool_calls == 2
    assert (
        provider.requests[1].phase_tool_results[0].status
        is ToolResultStatus.DEPENDENCY_UNAVAILABLE
    )


def test_rca_policy_cannot_omit_tool_backed_counter_evidence() -> None:
    with pytest.raises(ValueError, match="tool-backed counter-evidence"):
        task_policy(
            phases=(AgentState.EVIDENCE_GATHERING, AgentState.HYPOTHESIS_GENERATION),
            required_tool_phases=frozenset(),
        )


def test_counter_evidence_phase_cannot_complete_without_a_typed_tool_call() -> None:
    provider = ScriptedProvider([completed_turn(), completed_turn(final=True)])
    policy = task_policy(
        phases=(
            AgentState.HYPOTHESIS_GENERATION,
            AgentState.COUNTER_EVIDENCE_SEARCH,
        ),
        required_tool_phases=frozenset({AgentState.COUNTER_EVIDENCE_SEARCH}),
    )

    result = asyncio.run(
        make_orchestrator(provider).execute(
            run_request(), policy, profile(max_llm_calls=2)
        )
    )

    assert result.outcome is TerminalOutcome.FAILED
    assert result.failure_code == "REQUIRED_TOOL_PHASE_EMPTY"
    assert result.output is None


def test_run_authorization_denial_stops_before_provider_or_tools() -> None:
    provider = ScriptedProvider([])
    registry = ToolRegistry.load(ROOT, authorizer=lambda _definition, _context: True)
    orchestrator = DeterministicOrchestrator(
        registry, provider, run_authorizer=lambda _request: False
    )

    result = asyncio.run(orchestrator.execute(run_request(), task_policy(), profile()))

    assert result.outcome is TerminalOutcome.AUTHORIZATION_BLOCKED
    assert result.failure_code == "RUN_AUTHORIZATION_DENIED"
    assert [event.state for event in result.state_history] == [
        AgentState.CREATED,
        AgentState.AUTHORIZATION_BLOCKED,
    ]
    assert provider.requests == []


def test_agent_run_rejects_actor_context_bound_to_another_run() -> None:
    request = run_request()
    with pytest.raises(ValueError, match="identity does not match"):
        AgentRunRequest(
            agent_run_id=str(uuid4()),
            tool_context=request.tool_context,
            input_context=request.input_context,
        )


def test_trusted_actor_context_reaches_registry_authorizer_and_tool_handler() -> None:
    order_payload = json.loads(
        (
            ROOT / "services/manufacturing-core/contracts/v1/order-query.normal.json"
        ).read_text(encoding="utf-8")
    )
    observed_authorizer_contexts: list[ActorContext | None] = []
    observed_handler_contexts: list[ActorContext | None] = []

    def authorize(_definition: Any, context: ToolContext) -> bool:
        observed_authorizer_contexts.append(context.actor_context)
        return True

    async def read_order(_invocation: Any, context: ToolContext) -> ToolHandlerResult:
        observed_handler_contexts.append(context.actor_context)
        return ToolHandlerResult(ToolResultStatus.SUCCESS, order_payload)

    registry = ToolRegistry.load(
        ROOT,
        handlers={"core.order.read": read_order},
        authorizer=authorize,
    )
    provider = ScriptedProvider(
        [
            completed_turn(
                tool_calls=(
                    ToolCallRequest(
                        "core.order.read",
                        {"order_id": order_payload["order"]["id"]},
                    ),
                ),
                final=True,
            )
        ]
    )
    policy = task_policy(
        phases=(AgentState.EVIDENCE_GATHERING,),
        required_tool_phases=frozenset(),
        require_counter_evidence=False,
    )
    request = run_request()

    result = asyncio.run(
        DeterministicOrchestrator(
            registry, provider, run_authorizer=lambda _request: True
        ).execute(request, policy, profile(max_llm_calls=1))
    )

    assert result.outcome is TerminalOutcome.COMPLETED
    assert observed_authorizer_contexts == [request.tool_context.actor_context]
    assert observed_handler_contexts == [request.tool_context.actor_context]


def test_provider_cannot_request_a_tool_outside_the_trusted_allowlist() -> None:
    turn = completed_turn(
        tool_calls=(ToolCallRequest("ai.recovery.propose", {}),),
        final=True,
    )
    provider = ScriptedProvider([turn])
    policy = task_policy(
        phases=(AgentState.EVIDENCE_GATHERING,),
        required_tool_phases=frozenset(),
        require_counter_evidence=False,
    )

    result = asyncio.run(
        make_orchestrator(provider).execute(
            run_request(), policy, profile(max_llm_calls=1)
        )
    )

    assert result.outcome is TerminalOutcome.AUTHORIZATION_BLOCKED
    assert result.failure_code == "AUTHORIZATION_TOOL_NOT_ALLOWED"
    assert result.tool_trace == ()


def test_receiver_side_tool_authorization_denial_stops_the_agent_run() -> None:
    provider = ScriptedProvider(
        [
            completed_turn(
                tool_calls=(
                    ToolCallRequest("core.order.read", {"order_id": "ORDER-001"}),
                ),
                final=True,
            )
        ]
    )
    registry = ToolRegistry.load(ROOT, authorizer=lambda _definition, _context: False)
    policy = task_policy(
        phases=(AgentState.EVIDENCE_GATHERING,),
        required_tool_phases=frozenset(),
        require_counter_evidence=False,
    )
    result = asyncio.run(
        DeterministicOrchestrator(
            registry, provider, run_authorizer=lambda _request: True
        ).execute(run_request(), policy, profile(max_llm_calls=1))
    )

    assert result.outcome is TerminalOutcome.AUTHORIZATION_BLOCKED
    assert result.failure_code == "AUTHORIZATION_TOOL_DISPATCH_DENIED"
    assert result.tool_trace[0].status is ToolResultStatus.UNAUTHORIZED
    assert result.output is None


def test_tool_batch_is_preflighted_before_any_dispatch_when_budget_is_too_small() -> (
    None
):
    read = ToolCallRequest("core.order.read", {"order_id": "ORDER-001"})
    turn = completed_turn(tool_calls=(read, read), final=True)
    provider = ScriptedProvider([turn])
    policy = task_policy(
        phases=(AgentState.EVIDENCE_GATHERING,),
        required_tool_phases=frozenset(),
        require_counter_evidence=False,
    )

    result = asyncio.run(
        make_orchestrator(provider).execute(
            run_request(), policy, profile(max_llm_calls=1, max_tool_calls=1)
        )
    )

    assert result.outcome is TerminalOutcome.BUDGET_EXCEEDED
    assert result.failure_code == "TOOL_CALL_BUDGET_EXCEEDED"
    assert result.tool_trace == ()
    assert result.usage.tool_calls == 0


def test_tool_budget_preflights_all_sequential_batches_before_dispatch() -> None:
    read = ToolCallRequest("core.order.read", {"order_id": "ORDER-001"})
    provider = ScriptedProvider([completed_turn(tool_calls=(read, read), final=True)])
    policy = task_policy(
        phases=(AgentState.EVIDENCE_GATHERING,),
        required_tool_phases=frozenset(),
        require_counter_evidence=False,
    )

    result = asyncio.run(
        make_orchestrator(provider).execute(
            run_request(),
            policy,
            profile(max_llm_calls=1, max_tool_calls=1, max_parallel_tools=1),
        )
    )

    assert result.outcome is TerminalOutcome.BUDGET_EXCEEDED
    assert result.failure_code == "TOOL_CALL_BUDGET_EXCEEDED"
    assert result.tool_trace == ()
    assert result.usage.tool_calls == 0


def test_unallowlisted_later_tool_is_rejected_before_any_dispatch() -> None:
    read = ToolCallRequest("core.order.read", {"order_id": "ORDER-001"})
    unallowlisted = ToolCallRequest("twin.scheduling_snapshot.read", {})
    provider = ScriptedProvider(
        [completed_turn(tool_calls=(read, unallowlisted), final=True)]
    )
    policy = task_policy(
        phases=(AgentState.EVIDENCE_GATHERING,),
        required_tool_phases=frozenset(),
        require_counter_evidence=False,
    )

    result = asyncio.run(
        make_orchestrator(provider).execute(
            run_request(), policy, profile(max_llm_calls=1, max_parallel_tools=1)
        )
    )

    assert result.outcome is TerminalOutcome.AUTHORIZATION_BLOCKED
    assert result.failure_code == "AUTHORIZATION_TOOL_NOT_ALLOWED"
    assert result.tool_trace == ()
    assert result.usage.tool_calls == 0


def test_incomplete_phase_loop_stops_at_llm_call_budget() -> None:
    provider = ScriptedProvider(
        [
            ProviderTurn(False, ModelUsage(1, 1, Decimal("0.01"))),
            ProviderTurn(False, ModelUsage(1, 1, Decimal("0.01"))),
        ]
    )
    policy = task_policy(
        phases=(AgentState.EVIDENCE_GATHERING,),
        required_tool_phases=frozenset(),
        require_counter_evidence=False,
    )

    result = asyncio.run(
        make_orchestrator(provider).execute(
            run_request(), policy, profile(max_llm_calls=2)
        )
    )

    assert result.outcome is TerminalOutcome.BUDGET_EXCEEDED
    assert result.failure_code == "LLM_CALL_BUDGET_EXCEEDED"
    assert result.usage.llm_calls == 2
    assert len(provider.requests) == 2


def test_cost_overrun_is_recorded_and_the_output_is_not_published() -> None:
    provider = ScriptedProvider([completed_turn(final=True)])
    policy = task_policy(
        phases=(AgentState.EVIDENCE_GATHERING,),
        required_tool_phases=frozenset(),
        require_counter_evidence=False,
    )

    result = asyncio.run(
        make_orchestrator(provider).execute(
            run_request(),
            policy,
            profile(max_llm_calls=1, cost_budget=Decimal("0.005")),
        )
    )

    assert result.outcome is TerminalOutcome.BUDGET_EXCEEDED
    assert result.failure_code == "COST_BUDGET_EXCEEDED"
    assert result.usage.cost == Decimal("0.01")
    assert result.output is None


def test_zero_cost_budget_allows_zero_cost_and_rejects_nonzero_cost() -> None:
    from dataclasses import replace

    zero_turn = replace(
        completed_turn(final=True),
        usage=ModelUsage(input_tokens=10, output_tokens=5, cost=Decimal("0")),
    )
    provider = ScriptedProvider([zero_turn])
    policy = task_policy(
        phases=(AgentState.EVIDENCE_GATHERING,),
        required_tool_phases=frozenset(),
        require_counter_evidence=False,
    )
    ok_result = asyncio.run(
        make_orchestrator(provider).execute(
            run_request(),
            policy,
            profile(max_llm_calls=1, cost_budget=Decimal("0")),
        )
    )
    assert ok_result.outcome is TerminalOutcome.COMPLETED
    assert ok_result.usage.cost == Decimal("0")

    paid_provider = ScriptedProvider([completed_turn(final=True)])
    fail_result = asyncio.run(
        make_orchestrator(paid_provider).execute(
            run_request(),
            policy,
            profile(max_llm_calls=1, cost_budget=Decimal("0")),
        )
    )
    assert fail_result.outcome is TerminalOutcome.BUDGET_EXCEEDED
    assert fail_result.failure_code == "COST_BUDGET_EXCEEDED"


def test_invalid_schema_and_fabricated_reference_both_fail_closed() -> None:
    turns = rca_turns()
    turns[-1] = ProviderTurn(
        phase_complete=True,
        usage=ModelUsage(1, 1, Decimal("0.01")),
        phase_output={"phase_complete": True},
        final_output={"status": "NOT_IN_SCHEMA", "evidence_ids": ["EVIDENCE-1"]},
    )
    provider = ScriptedProvider(turns)
    result = asyncio.run(
        make_orchestrator(provider).execute(run_request(), task_policy(), profile())
    )
    assert result.outcome is TerminalOutcome.FAILED
    assert result.failure_code == "STRUCTURED_OUTPUT_INVALID"
    assert result.output is None

    turns = rca_turns()
    turns[-1] = ProviderTurn(
        phase_complete=True,
        usage=ModelUsage(1, 1, Decimal("0.01")),
        phase_output={"phase_complete": True},
        final_output={"status": "ABSTAIN", "evidence_ids": ["FABRICATED"]},
    )
    result = asyncio.run(
        make_orchestrator(ScriptedProvider(turns)).execute(
            run_request(), task_policy(), profile()
        )
    )
    assert result.outcome is TerminalOutcome.FAILED
    assert result.failure_code == "STRUCTURED_OUTPUT_INVALID"


def test_provider_timeout_terminates_run_with_wall_time_budget_outcome() -> None:
    class SlowProvider(ScriptedProvider):
        async def generate(
            self,
            request: ProviderRequest,
            *,
            max_output_tokens: int,
            remaining_cost: Decimal,
            cost_unit: str,
            timeout_seconds: float,
        ) -> ProviderTurn:
            await asyncio.sleep(timeout_seconds + 0.05)
            return completed_turn(final=True)

    provider = SlowProvider([])
    policy = task_policy(
        phases=(AgentState.EVIDENCE_GATHERING,),
        required_tool_phases=frozenset(),
        require_counter_evidence=False,
    )
    result = asyncio.run(
        make_orchestrator(provider).execute(
            run_request(), policy, profile(max_wall_time_seconds=0.02, max_llm_calls=1)
        )
    )
    assert result.outcome is TerminalOutcome.BUDGET_EXCEEDED
    assert result.failure_code == "WALL_TIME_BUDGET_EXCEEDED"


def test_provider_selector_binds_one_provider_for_the_entire_run() -> None:
    selected = ScriptedProvider(rca_turns())
    default = ScriptedProvider([])

    class Selector:
        calls = 0

        def select(
            self,
            _request: AgentRunRequest,
            _task_policy: AgentTaskPolicy,
            _budget_profile: AgentBudgetProfile,
        ) -> ScriptedProvider:
            self.calls += 1
            return selected

    selector = Selector()
    registry = ToolRegistry.load(ROOT, authorizer=lambda _definition, _context: True)
    orchestrator = DeterministicOrchestrator(
        registry,
        default,
        run_authorizer=lambda _request: True,
        provider_selector=selector,
    )

    result = asyncio.run(orchestrator.execute(run_request(), task_policy(), profile()))

    assert result.outcome is TerminalOutcome.ROOT_CAUSE_NOT_ESTABLISHED
    assert selector.calls == 1
    assert len(selected.requests) == len(rca_turns())
    assert default.requests == []


def test_budget_profile_rejects_invalid_or_implicit_limits() -> None:
    with pytest.raises(ValueError, match="max_parallel_tools"):
        profile(max_parallel_tools=0)
    with pytest.raises(ValueError, match="cost_unit"):
        profile(cost_unit=" ")
