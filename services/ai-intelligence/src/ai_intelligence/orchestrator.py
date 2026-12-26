"""Bounded, deterministic control plane for typed AI tool runs.

Provider output is treated as untrusted data. It can request only a tool ID and
input; the runtime binds version, authority, invocation identity, and WorldID,
then delegates schema and receiver-side authorization checks to ToolRegistry.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID, uuid4

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError

from .baseline import DeterministicTriageBaseline, TriageRequest
from .provider import ProviderExecutionError, ProviderFailureCode
from .tool_registry import (
    ToolContext,
    ToolDispatchError,
    ToolRegistry,
    ToolResult,
    ToolResultStatus,
)


class AgentState(StrEnum):
    CREATED = "CREATED"
    AUTHORIZED = "AUTHORIZED"
    CONTEXT_BOUND = "CONTEXT_BOUND"
    PLAN_READY = "PLAN_READY"
    EVIDENCE_GATHERING = "EVIDENCE_GATHERING"
    EVIDENCE_NORMALIZATION = "EVIDENCE_NORMALIZATION"
    HYPOTHESIS_GENERATION = "HYPOTHESIS_GENERATION"
    COUNTER_EVIDENCE_SEARCH = "COUNTER_EVIDENCE_SEARCH"
    VERIFICATION = "VERIFICATION"
    RECOMMENDATION_GENERATION = "RECOMMENDATION_GENERATION"
    OUTPUT_VALIDATION = "OUTPUT_VALIDATION"
    WAITING_FOR_ASYNC_TOOL = "WAITING_FOR_ASYNC_TOOL"
    NEEDS_HUMAN_INPUT = "NEEDS_HUMAN_INPUT"
    DEGRADED = "DEGRADED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    FAILED = "FAILED"
    AUTHORIZATION_BLOCKED = "AUTHORIZATION_BLOCKED"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"


class TerminalOutcome(StrEnum):
    COMPLETED = "COMPLETED"
    ROOT_CAUSE_NOT_ESTABLISHED = "ROOT_CAUSE_NOT_ESTABLISHED"
    CONFLICTING_EVIDENCE = "CONFLICTING_EVIDENCE"
    DEGRADED = "DEGRADED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    FAILED = "FAILED"
    AUTHORIZATION_BLOCKED = "AUTHORIZATION_BLOCKED"
    HUMAN_INPUT_REQUIRED = "HUMAN_INPUT_REQUIRED"
    CANCELLED = "CANCELLED"


_PHASE_ORDER = (
    AgentState.EVIDENCE_GATHERING,
    AgentState.EVIDENCE_NORMALIZATION,
    AgentState.HYPOTHESIS_GENERATION,
    AgentState.COUNTER_EVIDENCE_SEARCH,
    AgentState.VERIFICATION,
    AgentState.RECOMMENDATION_GENERATION,
)
_RETRYABLE_TOOL_STATUSES = frozenset(
    {
        ToolResultStatus.TIMEOUT,
        ToolResultStatus.DEPENDENCY_UNAVAILABLE,
        ToolResultStatus.RATE_LIMITED,
    }
)
_MODEL_OUTCOMES = frozenset(
    {
        TerminalOutcome.COMPLETED,
        TerminalOutcome.ROOT_CAUSE_NOT_ESTABLISHED,
        TerminalOutcome.CONFLICTING_EVIDENCE,
        TerminalOutcome.DEGRADED,
        TerminalOutcome.HUMAN_INPUT_REQUIRED,
    }
)


class OrchestrationError(Exception):
    """A safe, stable orchestration failure code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class BudgetExceeded(OrchestrationError):
    """The configured run budget was exhausted."""


@dataclass(frozen=True)
class ReferenceConstraint:
    """Allowlisted values for one schema-declared reference path in final output."""

    path: tuple[str | int, ...]
    allowed_values: frozenset[str]
    required: bool = False

    def __post_init__(self) -> None:
        if not self.path or not self.allowed_values:
            raise ValueError("reference constraints need a path and allowed values")


@dataclass(frozen=True)
class AgentBudgetProfile:
    """Policy supplied limits; this package intentionally defines no defaults."""

    max_wall_time_seconds: float
    max_llm_calls: int
    max_tool_calls: int
    max_calls_per_tool: int
    max_parallel_tools: int
    max_retries: int
    max_input_tokens: int
    max_output_tokens: int
    context_budget_tokens: int
    cost_budget: Decimal
    cost_unit: str
    max_async_jobs: int

    def __post_init__(self) -> None:
        if (
            not math.isfinite(self.max_wall_time_seconds)
            or self.max_wall_time_seconds <= 0
        ):
            raise ValueError("max_wall_time_seconds must be finite and positive")
        positive = (
            "max_llm_calls",
            "max_calls_per_tool",
            "max_parallel_tools",
            "context_budget_tokens",
        )
        nonnegative = (
            "max_tool_calls",
            "max_retries",
            "max_input_tokens",
            "max_output_tokens",
            "max_async_jobs",
        )
        for name in positive:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        for name in nonnegative:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        if (
            not isinstance(self.cost_budget, Decimal)
            or not self.cost_budget.is_finite()
            or self.cost_budget < 0
        ):
            raise ValueError("cost_budget must be a finite, non-negative Decimal")
        if not self.cost_unit.strip():
            raise ValueError("cost_unit must be explicit")


@dataclass(frozen=True)
class AgentTaskPolicy:
    """Trusted task profile; model output cannot change phases or the output schema."""

    task_type: str
    phases: tuple[AgentState, ...]
    output_schema: Mapping[str, Any]
    required_tool_phases: frozenset[AgentState] = frozenset()
    require_counter_evidence: bool = False
    reference_constraints: tuple[ReferenceConstraint, ...] = ()

    def __post_init__(self) -> None:
        if not self.task_type.strip():
            raise ValueError("task_type must be nonblank")
        if not self.phases:
            raise ValueError("at least one phase is required")
        if len(set(self.phases)) != len(self.phases):
            raise ValueError("task phases must be unique")
        if any(
            not isinstance(phase, AgentState) or phase not in _PHASE_ORDER
            for phase in self.phases
        ):
            raise ValueError("task policy contains a non-processing state")
        if tuple(sorted(self.phases, key=_PHASE_ORDER.index)) != self.phases:
            raise ValueError("task phases must follow the canonical order")
        if not self.required_tool_phases.issubset(self.phases):
            raise ValueError("required tool phase is not present in task phases")
        if any(
            not isinstance(phase, AgentState) for phase in self.required_tool_phases
        ):
            raise ValueError("required tool phases must be canonical AgentState values")
        if self.require_counter_evidence and (
            AgentState.HYPOTHESIS_GENERATION not in self.phases
            or AgentState.COUNTER_EVIDENCE_SEARCH not in self.phases
            or AgentState.COUNTER_EVIDENCE_SEARCH not in self.required_tool_phases
        ):
            raise ValueError("RCA policy requires tool-backed counter-evidence search")
        try:
            Draft202012Validator.check_schema(dict(self.output_schema))
        except (SchemaError, TypeError, ValueError) as error:
            raise ValueError("output_schema is not a valid JSON Schema") from error


@dataclass(frozen=True)
class AgentRunRequest:
    agent_run_id: str
    tool_context: ToolContext
    input_context: Mapping[str, Any]

    def __post_init__(self) -> None:
        try:
            UUID(self.agent_run_id)
        except (ValueError, TypeError, AttributeError):
            raise ValueError("agent_run_id must be a UUID") from None
        actor_context = self.tool_context.actor_context
        if actor_context is None:
            raise ValueError("trusted ActorContext is required for AgentRun")
        if actor_context.agent_run_id != self.agent_run_id:
            raise ValueError("ActorContext AgentRun identity does not match request")
        try:
            json.dumps(dict(self.input_context), allow_nan=False)
        except (TypeError, ValueError):
            raise ValueError(
                "input_context must contain JSON-compatible values"
            ) from None


@dataclass(frozen=True)
class ToolCallRequest:
    """Untrusted provider request. Identity and authority are runtime bound."""

    tool_id: str
    input: Mapping[str, Any]


@dataclass(frozen=True)
class ModelUsage:
    input_tokens: int
    output_tokens: int
    cost: Decimal


@dataclass(frozen=True)
class ProviderTurn:
    phase_complete: bool
    usage: ModelUsage
    tool_calls: tuple[ToolCallRequest, ...] = ()
    phase_output: Mapping[str, Any] | None = None
    final_output: Mapping[str, Any] | None = None
    requested_outcome: TerminalOutcome | None = None


@dataclass(frozen=True)
class PhaseArtifact:
    phase: AgentState
    value: Mapping[str, Any]


@dataclass(frozen=True)
class ProviderRequest:
    agent_run_id: str
    task_type: str
    phase: AgentState
    input_context: Mapping[str, Any]
    prior_phase_artifacts: tuple[PhaseArtifact, ...]
    phase_tool_results: tuple[ToolResult, ...]


class AgentProvider(Protocol):
    """Provider adapter; concrete remote/local/test-double modes are injected."""

    def estimate_input_tokens(self, request: ProviderRequest) -> int: ...

    async def generate(
        self,
        request: ProviderRequest,
        *,
        max_output_tokens: int,
        remaining_cost: Decimal,
        cost_unit: str,
        timeout_seconds: float,
    ) -> ProviderTurn: ...


class RunProviderSelector(Protocol):
    """Select one provider before a run's first model turn."""

    def select(
        self,
        request: AgentRunRequest,
        task_policy: AgentTaskPolicy,
        budget_profile: AgentBudgetProfile,
    ) -> AgentProvider: ...


@dataclass(frozen=True)
class RunEvent:
    state: AgentState
    elapsed_seconds: float


@dataclass(frozen=True)
class ToolCallTrace:
    tool_id: str
    tool_version: int
    invocation_id: str
    phase: AgentState
    status: ToolResultStatus
    elapsed_seconds: float
    retry_count: int
    error_code: str | None = None


@dataclass
class BudgetUsage:
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    retries: int = 0
    async_jobs: int = 0
    cost: Decimal = Decimal("0")
    calls_by_tool: Counter[str] = field(default_factory=Counter)
    calls_by_phase: Counter[AgentState] = field(default_factory=Counter)


class BudgetLedger:
    """Synchronous accounting shared by sequential model and bounded tool calls."""

    def __init__(
        self,
        profile: AgentBudgetProfile,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.profile = profile
        self._clock = clock
        self._started = clock()
        self.usage = BudgetUsage()

    @property
    def elapsed_seconds(self) -> float:
        return max(0.0, self._clock() - self._started)

    @property
    def remaining_wall_seconds(self) -> float:
        return max(0.0, self.profile.max_wall_time_seconds - self.elapsed_seconds)

    @property
    def remaining_output_tokens(self) -> int:
        return max(0, self.profile.max_output_tokens - self.usage.output_tokens)

    @property
    def remaining_cost(self) -> Decimal:
        return max(Decimal("0"), self.profile.cost_budget - self.usage.cost)

    def check_wall_time(self) -> None:
        if self.remaining_wall_seconds <= 0:
            raise BudgetExceeded("WALL_TIME_BUDGET_EXCEEDED")

    def begin_model_call(self, estimated_input_tokens: int) -> None:
        self.check_wall_time()
        if self.usage.llm_calls >= self.profile.max_llm_calls:
            raise BudgetExceeded("LLM_CALL_BUDGET_EXCEEDED")
        if (
            isinstance(estimated_input_tokens, bool)
            or not isinstance(estimated_input_tokens, int)
            or estimated_input_tokens < 0
        ):
            raise OrchestrationError("INVALID_INPUT_TOKEN_ESTIMATE")
        if estimated_input_tokens > self.profile.context_budget_tokens:
            raise BudgetExceeded("CONTEXT_BUDGET_EXCEEDED")
        if (
            self.usage.input_tokens + estimated_input_tokens
            > self.profile.max_input_tokens
        ):
            raise BudgetExceeded("INPUT_TOKEN_BUDGET_EXCEEDED")
        if self.remaining_output_tokens <= 0:
            raise BudgetExceeded("OUTPUT_TOKEN_BUDGET_EXCEEDED")
        if self.remaining_cost < 0 or (
            self.profile.cost_budget > 0 and self.remaining_cost == 0
        ):
            raise BudgetExceeded("COST_BUDGET_EXCEEDED")
        self.usage.llm_calls += 1

    def record_model_usage(self, usage: ModelUsage) -> None:
        for name, value in (
            ("input_tokens", usage.input_tokens),
            ("output_tokens", usage.output_tokens),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise OrchestrationError("INVALID_MODEL_USAGE")
            if name == "input_tokens" and value > self.profile.context_budget_tokens:
                raise BudgetExceeded("CONTEXT_BUDGET_EXCEEDED")
        if (
            not isinstance(usage.cost, Decimal)
            or not usage.cost.is_finite()
            or usage.cost < 0
        ):
            raise OrchestrationError("INVALID_MODEL_USAGE")
        self.usage.input_tokens += usage.input_tokens
        self.usage.output_tokens += usage.output_tokens
        self.usage.cost += usage.cost
        if self.usage.input_tokens > self.profile.max_input_tokens:
            raise BudgetExceeded("INPUT_TOKEN_BUDGET_EXCEEDED")
        if self.usage.output_tokens > self.profile.max_output_tokens:
            raise BudgetExceeded("OUTPUT_TOKEN_BUDGET_EXCEEDED")
        if self.usage.cost > self.profile.cost_budget:
            raise BudgetExceeded("COST_BUDGET_EXCEEDED")

    def reserve_tool_call(self, tool_id: str, phase: AgentState) -> None:
        self.check_wall_time()
        if self.usage.tool_calls >= self.profile.max_tool_calls:
            raise BudgetExceeded("TOOL_CALL_BUDGET_EXCEEDED")
        if self.usage.calls_by_tool[tool_id] >= self.profile.max_calls_per_tool:
            raise BudgetExceeded("PER_TOOL_CALL_BUDGET_EXCEEDED")
        self.usage.tool_calls += 1
        self.usage.calls_by_tool[tool_id] += 1
        self.usage.calls_by_phase[phase] += 1

    def preflight_tool_batch(self, tool_ids: Sequence[str]) -> None:
        self.check_wall_time()
        if self.usage.tool_calls + len(tool_ids) > self.profile.max_tool_calls:
            raise BudgetExceeded("TOOL_CALL_BUDGET_EXCEEDED")
        requested = Counter(tool_ids)
        if any(
            self.usage.calls_by_tool[tool_id] + count > self.profile.max_calls_per_tool
            for tool_id, count in requested.items()
        ):
            raise BudgetExceeded("PER_TOOL_CALL_BUDGET_EXCEEDED")

    def reserve_retry(self) -> None:
        if self.usage.retries >= self.profile.max_retries:
            raise BudgetExceeded("RETRY_BUDGET_EXCEEDED")
        self.usage.retries += 1

    def reserve_async_job(self) -> None:
        if self.usage.async_jobs >= self.profile.max_async_jobs:
            raise BudgetExceeded("ASYNC_JOB_BUDGET_EXCEEDED")
        self.usage.async_jobs += 1


class StructuredOutputGate:
    """Strict JSON Schema validation before a structured result can be returned."""

    @staticmethod
    def validate(
        payload: Mapping[str, Any],
        schema: Mapping[str, Any],
        reference_constraints: Sequence[ReferenceConstraint] = (),
    ) -> None:
        try:
            normalized = dict(payload)
            json.dumps(normalized, allow_nan=False)
            validator = Draft202012Validator(
                dict(schema), format_checker=Draft202012Validator.FORMAT_CHECKER
            )
            validator.validate(normalized)
            for constraint in reference_constraints:
                value: Any = normalized
                try:
                    for part in constraint.path:
                        value = value[part]
                except (KeyError, IndexError, TypeError):
                    if constraint.required:
                        raise ValueError("required reference is missing") from None
                    continue
                values = value if isinstance(value, list) else [value]
                if not values or any(
                    not isinstance(reference, str)
                    or reference not in constraint.allowed_values
                    for reference in values
                ):
                    raise ValueError("output reference is not bound to run context")
        except (TypeError, ValueError, SchemaError, ValidationError):
            raise OrchestrationError("STRUCTURED_OUTPUT_INVALID") from None


class _RunStateMachine:
    def __init__(self, phases: Sequence[AgentState], ledger: BudgetLedger) -> None:
        self._ledger = ledger
        self._sequence = (
            AgentState.CREATED,
            AgentState.AUTHORIZED,
            AgentState.CONTEXT_BOUND,
            AgentState.PLAN_READY,
            *phases,
            AgentState.OUTPUT_VALIDATION,
            AgentState.COMPLETED,
        )
        self._index = 0
        self.events = [RunEvent(AgentState.CREATED, 0.0)]

    @property
    def state(self) -> AgentState:
        return self._sequence[self._index]

    def advance(self, target: AgentState) -> None:
        if (
            self._index + 1 >= len(self._sequence)
            or target != self._sequence[self._index + 1]
        ):
            raise OrchestrationError("ILLEGAL_STATE_TRANSITION")
        self._index += 1
        self.events.append(RunEvent(target, self._ledger.elapsed_seconds))

    def terminate(self, terminal_state: AgentState) -> None:
        if terminal_state not in {
            AgentState.NEEDS_HUMAN_INPUT,
            AgentState.DEGRADED,
            AgentState.BUDGET_EXCEEDED,
            AgentState.FAILED,
            AgentState.AUTHORIZATION_BLOCKED,
            AgentState.CANCELLED,
        }:
            raise ValueError("state is not a supported terminal state")
        if self.state in {
            AgentState.COMPLETED,
            AgentState.NEEDS_HUMAN_INPUT,
            AgentState.DEGRADED,
            AgentState.BUDGET_EXCEEDED,
            AgentState.FAILED,
            AgentState.AUTHORIZATION_BLOCKED,
            AgentState.CANCELLED,
        }:
            return
        self._sequence = (*self._sequence[: self._index + 1], terminal_state)
        self._index += 1
        self.events.append(RunEvent(terminal_state, self._ledger.elapsed_seconds))


RunAuthorizer = Callable[[AgentRunRequest], bool]


@dataclass(frozen=True)
class AgentRunResult:
    agent_run_id: str
    outcome: TerminalOutcome
    state_history: tuple[RunEvent, ...]
    tool_trace: tuple[ToolCallTrace, ...]
    usage: BudgetUsage
    output: Mapping[str, Any] | None = None
    failure_code: str | None = None


class DeterministicOrchestrator:
    """Runs a trusted task profile through ordered phases and bounded typed tools."""

    def __init__(
        self,
        registry: ToolRegistry,
        provider: AgentProvider,
        run_authorizer: RunAuthorizer,
        *,
        provider_selector: RunProviderSelector | None = None,
        clock: Callable[[], float] = time.monotonic,
        invocation_id_factory: Callable[[], str] = lambda: str(uuid4()),
    ) -> None:
        self._registry = registry
        self._provider = provider
        self._provider_selector = provider_selector
        self._run_authorizer = run_authorizer
        self._clock = clock
        self._invocation_id_factory = invocation_id_factory

    async def execute(
        self,
        request: AgentRunRequest,
        task_policy: AgentTaskPolicy,
        budget_profile: AgentBudgetProfile,
    ) -> AgentRunResult:
        ledger = BudgetLedger(budget_profile, clock=self._clock)
        machine = _RunStateMachine(task_policy.phases, ledger)
        trace: list[ToolCallTrace] = []
        output: Mapping[str, Any] | None = None
        outcome = TerminalOutcome.FAILED
        failure_code: str | None = None
        try:
            if request.tool_context.task_type != task_policy.task_type:
                raise OrchestrationError("TASK_POLICY_MISMATCH")
            try:
                authorized = self._run_authorizer(request)
            except Exception:
                authorized = False
            if authorized is not True:
                machine.terminate(AgentState.AUTHORIZATION_BLOCKED)
                outcome = TerminalOutcome.AUTHORIZATION_BLOCKED
                failure_code = "RUN_AUTHORIZATION_DENIED"
                return self._result(
                    request, outcome, machine, trace, ledger, output, failure_code
                )
            machine.advance(AgentState.AUTHORIZED)
            if not request.tool_context.world_id.strip():
                raise OrchestrationError("WORLD_CONTEXT_MISSING")
            machine.advance(AgentState.CONTEXT_BOUND)
            machine.advance(AgentState.PLAN_READY)

            run_provider = (
                self._provider
                if self._provider_selector is None
                else self._provider_selector.select(
                    request, task_policy, budget_profile
                )
            )
            if not callable(
                getattr(run_provider, "estimate_input_tokens", None)
            ) or not callable(getattr(run_provider, "generate", None)):
                raise OrchestrationError("RUN_PROVIDER_SELECTION_INVALID")

            artifacts: list[PhaseArtifact] = []
            for phase_index, phase in enumerate(task_policy.phases):
                machine.advance(phase)
                phase_results: list[ToolResult] = []
                phase_tool_start = ledger.usage.calls_by_phase[phase]
                while True:
                    provider_request = ProviderRequest(
                        agent_run_id=request.agent_run_id,
                        task_type=task_policy.task_type,
                        phase=phase,
                        input_context=request.input_context,
                        prior_phase_artifacts=tuple(artifacts),
                        phase_tool_results=tuple(phase_results),
                    )
                    estimated_tokens = run_provider.estimate_input_tokens(
                        provider_request
                    )
                    ledger.begin_model_call(estimated_tokens)
                    remaining_wall = ledger.remaining_wall_seconds
                    if remaining_wall <= 0:
                        raise BudgetExceeded("WALL_TIME_BUDGET_EXCEEDED")
                    turn = await asyncio.wait_for(
                        run_provider.generate(
                            provider_request,
                            max_output_tokens=ledger.remaining_output_tokens,
                            remaining_cost=ledger.remaining_cost,
                            cost_unit=budget_profile.cost_unit,
                            timeout_seconds=remaining_wall,
                        ),
                        timeout=remaining_wall,
                    )
                    ledger.record_model_usage(turn.usage)
                    results = await self._execute_tool_batch(
                        turn.tool_calls,
                        phase,
                        request.tool_context,
                        budget_profile,
                        ledger,
                        trace,
                    )
                    phase_results.extend(results)
                    if not turn.phase_complete:
                        if (
                            turn.phase_output is not None
                            or turn.final_output is not None
                            or turn.requested_outcome is not None
                        ):
                            raise OrchestrationError("INCOMPLETE_PHASE_HAS_OUTPUT")
                        continue
                    if not isinstance(turn.phase_output, Mapping):
                        raise OrchestrationError("PHASE_OUTPUT_MISSING")
                    try:
                        json.dumps(dict(turn.phase_output), allow_nan=False)
                    except (TypeError, ValueError):
                        raise OrchestrationError("PHASE_OUTPUT_INVALID") from None
                    if (
                        phase in task_policy.required_tool_phases
                        and ledger.usage.calls_by_phase[phase] == phase_tool_start
                    ):
                        raise OrchestrationError("REQUIRED_TOOL_PHASE_EMPTY")
                    is_final_phase = phase_index == len(task_policy.phases) - 1
                    if is_final_phase:
                        if not isinstance(turn.final_output, Mapping):
                            raise OrchestrationError("FINAL_OUTPUT_MISSING")
                        if turn.requested_outcome is not None and (
                            not isinstance(turn.requested_outcome, TerminalOutcome)
                            or turn.requested_outcome not in _MODEL_OUTCOMES
                        ):
                            raise OrchestrationError("INVALID_MODEL_TERMINAL_OUTCOME")
                        output = turn.final_output
                        outcome = turn.requested_outcome or TerminalOutcome.COMPLETED
                    elif (
                        turn.final_output is not None
                        or turn.requested_outcome is not None
                    ):
                        raise OrchestrationError("FINAL_OUTPUT_BEFORE_FINAL_PHASE")
                    artifacts.append(PhaseArtifact(phase, dict(turn.phase_output)))
                    break

            ledger.check_wall_time()
            machine.advance(AgentState.OUTPUT_VALIDATION)
            if output is None:
                raise OrchestrationError("FINAL_OUTPUT_MISSING")
            StructuredOutputGate.validate(
                output,
                task_policy.output_schema,
                task_policy.reference_constraints,
            )
            ledger.check_wall_time()
            if outcome == TerminalOutcome.HUMAN_INPUT_REQUIRED:
                machine.terminate(AgentState.NEEDS_HUMAN_INPUT)
            elif outcome == TerminalOutcome.DEGRADED:
                machine.terminate(AgentState.DEGRADED)
            else:
                machine.advance(AgentState.COMPLETED)
        except BudgetExceeded as error:
            machine.terminate(AgentState.BUDGET_EXCEEDED)
            outcome = TerminalOutcome.BUDGET_EXCEEDED
            failure_code = error.code
            output = None
        except TimeoutError:
            machine.terminate(AgentState.BUDGET_EXCEEDED)
            outcome = TerminalOutcome.BUDGET_EXCEEDED
            failure_code = "WALL_TIME_BUDGET_EXCEEDED"
            output = None
        except asyncio.CancelledError:
            machine.terminate(AgentState.CANCELLED)
            outcome = TerminalOutcome.CANCELLED
            failure_code = "RUN_CANCELLED"
            output = None
        except OrchestrationError as error:
            terminal_state = (
                AgentState.AUTHORIZATION_BLOCKED
                if error.code.startswith("AUTHORIZATION_")
                else AgentState.FAILED
            )
            machine.terminate(terminal_state)
            outcome = (
                TerminalOutcome.AUTHORIZATION_BLOCKED
                if terminal_state == AgentState.AUTHORIZATION_BLOCKED
                else TerminalOutcome.FAILED
            )
            failure_code = error.code
            output = None
        except ProviderExecutionError as error:
            if error.failure.code is ProviderFailureCode.QUOTA_EXCEEDED:
                machine.terminate(AgentState.BUDGET_EXCEEDED)
                outcome = TerminalOutcome.BUDGET_EXCEEDED
                failure_code = "PROVIDER_QUOTA_EXCEEDED"
            else:
                machine.terminate(AgentState.FAILED)
                outcome = TerminalOutcome.FAILED
                failure_code = error.failure.code.value
            output = None
        except Exception as error:
            logging.getLogger("uvicorn.error").warning(
                "orchestrator_failed run_id=%s error_type=%s code=%s detail=%s",
                request.agent_run_id,
                type(error).__name__,
                getattr(error, "code", None),
                str(error)[:200],
            )
            machine.terminate(AgentState.FAILED)
            outcome = TerminalOutcome.FAILED
            failure_code = "ORCHESTRATION_FAILED"
            output = None
        return self._result(
            request, outcome, machine, trace, ledger, output, failure_code
        )

    async def execute_deterministic_triage(
        self,
        request: AgentRunRequest,
        task_policy: AgentTaskPolicy,
        budget_profile: AgentBudgetProfile,
        triage_request: TriageRequest,
    ) -> AgentRunResult:
        """Execute the no-LLM triage fallback through trusted run/output gates.

        This is deliberately limited to one evidence-normalization phase. It is
        not an RCA task, cannot satisfy required-tool/counter-evidence policies,
        and never dispatches a tool or calls the configured model provider.
        """
        ledger = BudgetLedger(budget_profile, clock=self._clock)
        machine = _RunStateMachine(task_policy.phases, ledger)
        trace: list[ToolCallTrace] = []
        output: Mapping[str, Any] | None = None
        outcome = TerminalOutcome.FAILED
        failure_code: str | None = None
        try:
            if request.tool_context.task_type != task_policy.task_type:
                raise OrchestrationError("TASK_POLICY_MISMATCH")
            if (
                task_policy.phases != (AgentState.EVIDENCE_NORMALIZATION,)
                or task_policy.required_tool_phases
                or task_policy.require_counter_evidence
            ):
                raise OrchestrationError("BASELINE_TASK_POLICY_UNSUPPORTED")
            if request.input_context.get("case_id") != triage_request.case_id:
                raise OrchestrationError("BASELINE_CASE_CONTEXT_MISMATCH")
            try:
                authorized = self._run_authorizer(request)
            except Exception:
                authorized = False
            if authorized is not True:
                machine.terminate(AgentState.AUTHORIZATION_BLOCKED)
                outcome = TerminalOutcome.AUTHORIZATION_BLOCKED
                failure_code = "RUN_AUTHORIZATION_DENIED"
                return self._result(
                    request, outcome, machine, trace, ledger, output, failure_code
                )
            machine.advance(AgentState.AUTHORIZED)
            if not request.tool_context.world_id.strip():
                raise OrchestrationError("WORLD_CONTEXT_MISSING")
            machine.advance(AgentState.CONTEXT_BOUND)
            machine.advance(AgentState.PLAN_READY)
            machine.advance(AgentState.EVIDENCE_NORMALIZATION)
            output = DeterministicTriageBaseline().evaluate(triage_request).as_dict()
            ledger.check_wall_time()
            machine.advance(AgentState.OUTPUT_VALIDATION)
            StructuredOutputGate.validate(
                output,
                task_policy.output_schema,
                task_policy.reference_constraints,
            )
            ledger.check_wall_time()
            outcome = TerminalOutcome.COMPLETED
            machine.advance(AgentState.COMPLETED)
        except BudgetExceeded as error:
            machine.terminate(AgentState.BUDGET_EXCEEDED)
            outcome = TerminalOutcome.BUDGET_EXCEEDED
            failure_code = error.code
            output = None
        except OrchestrationError as error:
            terminal_state = (
                AgentState.AUTHORIZATION_BLOCKED
                if error.code.startswith("AUTHORIZATION_")
                else AgentState.FAILED
            )
            machine.terminate(terminal_state)
            outcome = (
                TerminalOutcome.AUTHORIZATION_BLOCKED
                if terminal_state == AgentState.AUTHORIZATION_BLOCKED
                else TerminalOutcome.FAILED
            )
            failure_code = error.code
            output = None
        except ProviderExecutionError as error:
            if error.failure.code is ProviderFailureCode.QUOTA_EXCEEDED:
                machine.terminate(AgentState.BUDGET_EXCEEDED)
                outcome = TerminalOutcome.BUDGET_EXCEEDED
                failure_code = "PROVIDER_QUOTA_EXCEEDED"
            else:
                machine.terminate(AgentState.FAILED)
                outcome = TerminalOutcome.FAILED
                failure_code = error.failure.code.value
            output = None
        except Exception as error:
            logging.getLogger("uvicorn.error").warning(
                "orchestrator_failed run_id=%s error_type=%s code=%s detail=%s",
                request.agent_run_id,
                type(error).__name__,
                getattr(error, "code", None),
                str(error)[:200],
            )
            machine.terminate(AgentState.FAILED)
            outcome = TerminalOutcome.FAILED
            failure_code = "ORCHESTRATION_FAILED"
            output = None
        return self._result(
            request, outcome, machine, trace, ledger, output, failure_code
        )

    async def _execute_tool_batch(
        self,
        tool_calls: Sequence[ToolCallRequest],
        phase: AgentState,
        context: ToolContext,
        budget_profile: AgentBudgetProfile,
        ledger: BudgetLedger,
        trace: list[ToolCallTrace],
    ) -> list[ToolResult]:
        results: list[ToolResult] = []
        batch_size = budget_profile.max_parallel_tools
        definitions = self._registry.definitions
        for call in tool_calls:
            if not isinstance(call, ToolCallRequest):
                raise OrchestrationError("INVALID_TOOL_CALL")
            if not isinstance(call.input, Mapping):
                raise OrchestrationError("INVALID_TOOL_INPUT")
            try:
                json.dumps(dict(call.input), allow_nan=False)
            except (TypeError, ValueError):
                raise OrchestrationError("INVALID_TOOL_INPUT") from None
            if call.tool_id not in definitions:
                raise OrchestrationError("UNKNOWN_TOOL_REQUEST")
            if call.tool_id not in context.allowed_tool_ids:
                raise OrchestrationError("AUTHORIZATION_TOOL_NOT_ALLOWED")
        ledger.preflight_tool_batch([call.tool_id for call in tool_calls])
        for offset in range(0, len(tool_calls), batch_size):
            batch = tool_calls[offset : offset + batch_size]
            batch_results = await asyncio.gather(
                *(
                    self._execute_one_tool(
                        call, phase, context, budget_profile, ledger, trace
                    )
                    for call in batch
                ),
                return_exceptions=True,
            )
            for result in batch_results:
                if isinstance(result, asyncio.CancelledError):
                    raise result
                if isinstance(result, BaseException):
                    raise result
                results.append(result)
        return results

    async def _execute_one_tool(
        self,
        call: ToolCallRequest,
        phase: AgentState,
        context: ToolContext,
        budget_profile: AgentBudgetProfile,
        ledger: BudgetLedger,
        trace: list[ToolCallTrace],
    ) -> ToolResult:
        definitions = self._registry.definitions
        definition = definitions.get(call.tool_id)
        if definition is None:
            raise OrchestrationError("UNKNOWN_TOOL_REQUEST")
        if call.tool_id not in context.allowed_tool_ids:
            raise OrchestrationError("AUTHORIZATION_TOOL_NOT_ALLOWED")
        if not isinstance(call.input, Mapping):
            raise OrchestrationError("INVALID_TOOL_INPUT")

        retry_count = 0
        while True:
            ledger.reserve_tool_call(call.tool_id, phase)
            invocation_id = self._invocation_id_factory()
            raw_invocation = {
                "tool_id": definition.tool_id,
                "tool_version": definition.version,
                "invocation_id": invocation_id,
                "world_id": context.world_id,
                "authority": definition.authority.value,
                "input": dict(call.input),
            }
            started = self._clock()
            try:
                result = await asyncio.wait_for(
                    self._registry.dispatch(raw_invocation, context),
                    timeout=ledger.remaining_wall_seconds,
                )
            except ToolDispatchError as error:
                status = error.status
                result = ToolResult(
                    tool_id=definition.tool_id,
                    tool_version=definition.version,
                    invocation_id=invocation_id,
                    world_id=context.world_id,
                    status=status,
                    error_code=error.code,
                )
            except TimeoutError:
                raise BudgetExceeded("WALL_TIME_BUDGET_EXCEEDED") from None
            elapsed = max(0.0, self._clock() - started)
            trace.append(
                ToolCallTrace(
                    tool_id=result.tool_id,
                    tool_version=result.tool_version,
                    invocation_id=result.invocation_id,
                    phase=phase,
                    status=result.status,
                    elapsed_seconds=elapsed,
                    retry_count=retry_count,
                    error_code=result.error_code,
                )
            )
            if result.status is ToolResultStatus.UNAUTHORIZED:
                raise OrchestrationError("AUTHORIZATION_TOOL_DISPATCH_DENIED")
            if result.status not in _RETRYABLE_TOOL_STATUSES:
                return result
            retry_limit = min(definition.max_retries, budget_profile.max_retries)
            if retry_count >= retry_limit:
                return result
            ledger.reserve_retry()
            retry_count += 1

    @staticmethod
    def _result(
        request: AgentRunRequest,
        outcome: TerminalOutcome,
        machine: _RunStateMachine,
        trace: Sequence[ToolCallTrace],
        ledger: BudgetLedger,
        output: Mapping[str, Any] | None,
        failure_code: str | None,
    ) -> AgentRunResult:
        return AgentRunResult(
            agent_run_id=request.agent_run_id,
            outcome=outcome,
            state_history=tuple(machine.events),
            tool_trace=tuple(trace),
            usage=ledger.usage,
            output=dict(output) if output is not None else None,
            failure_code=failure_code,
        )
