"""Bridge the audited provider gateway to the bounded agent orchestrator."""

from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from .behavior import AIBehaviorBundle
from .egress import OutboundPayload
from .orchestrator import (
    AgentProvider,
    ModelUsage,
    ProviderRequest,
    ProviderTurn,
    TerminalOutcome,
    ToolCallRequest,
)
from .provider import (
    LLMProvider,
    ProviderCallRequest,
    ProviderGateway,
    ProviderInvocation,
    ProviderQuotaError,
    ProviderTransientError,
    ProviderUsage,
)

PayloadBuilder = Callable[[ProviderRequest, int, Decimal, str], OutboundPayload]
TokenEstimator = Callable[[ProviderRequest], int]
InvocationSink = Callable[[ProviderInvocation], None]


class AgentProviderResponseError(ValueError):
    """Stable, payload-free error for malformed provider turn output."""


@dataclass(frozen=True, slots=True)
class GatewayAgentProvider(AgentProvider):
    """Run one agent turn through a version-bound, audited provider gateway.

    Prompt rendering and field-level source/rights attestations are supplied by
    the trusted application composition. There is no permissive default: a
    remote call cannot be made without a payload builder, token estimator and
    invocation recorder.
    """

    gateway: ProviderGateway
    llm_provider: LLMProvider
    behavior_bundle: AIBehaviorBundle
    build_payload: PayloadBuilder
    estimate_tokens: TokenEstimator
    invocation_sink: InvocationSink
    max_turn_output_tokens: int | None = None
    provider_retry_limit: int = 0
    max_provider_retry_after_seconds: float = 0.0

    def __post_init__(self) -> None:
        for name in ("build_payload", "estimate_tokens", "invocation_sink"):
            if not callable(getattr(self, name)):
                raise ValueError(f"{name} is required for provider composition")
        if self.behavior_bundle.provider != self.llm_provider.identity:
            raise ValueError("provider identity does not match behavior bundle")
        if (
            type(self.provider_retry_limit) is not int
            or self.provider_retry_limit not in (0, 1)
            or not math.isfinite(self.max_provider_retry_after_seconds)
            or self.max_provider_retry_after_seconds < 0
        ):
            raise ValueError("provider retry policy must be bounded to one retry")

    def estimate_input_tokens(self, request: ProviderRequest) -> int:
        value = self.estimate_tokens(request)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("token estimator must return a non-negative integer")
        return value

    async def generate(
        self,
        request: ProviderRequest,
        *,
        max_output_tokens: int,
        remaining_cost: Decimal,
        cost_unit: str,
        timeout_seconds: float,
    ) -> ProviderTurn:
        turn_output_tokens = (
            min(max_output_tokens, self.max_turn_output_tokens)
            if self.max_turn_output_tokens is not None
            else max_output_tokens
        )
        payload = self.build_payload(
            request, turn_output_tokens, remaining_cost, cost_unit
        )
        if not isinstance(payload, OutboundPayload):
            raise ValueError("provider payload builder must return OutboundPayload")
        estimated_total_tokens = self.estimate_input_tokens(request) + max(
            0, turn_output_tokens
        )
        call_request = ProviderCallRequest(
            agent_run_id=request.agent_run_id,
            task_type=request.task_type,
            payload=payload,
            timeout_seconds=timeout_seconds,
            estimated_tokens=estimated_total_tokens,
        )
        retry_started = time.monotonic()
        invocation: ProviderInvocation | None = None
        for attempt in range(self.provider_retry_limit + 1):
            try:
                invocation = await self.gateway.invoke(
                    call_request,
                    self.behavior_bundle,
                    self.llm_provider,
                )
                break
            except (ProviderQuotaError, ProviderTransientError) as error:
                retry_after = error.failure.retry_after_seconds
                if (
                    isinstance(error, ProviderTransientError)
                    and retry_after is None
                    and self.max_provider_retry_after_seconds > 0
                ):
                    retry_after = min(
                        self.max_provider_retry_after_seconds,
                        0.5 * (2**attempt),
                    )
                elapsed = time.monotonic() - retry_started
                if (
                    attempt >= self.provider_retry_limit
                    or retry_after is None
                    or retry_after < 0
                    or retry_after > self.max_provider_retry_after_seconds
                    or elapsed + retry_after >= timeout_seconds
                ):
                    raise
                await asyncio.sleep(retry_after)
        if invocation is None:
            raise RuntimeError("PROVIDER_INVOCATION_UNAVAILABLE")
        try:
            self.invocation_sink(invocation)
        except Exception:
            raise RuntimeError("PROVIDER_INVOCATION_RECORDING_FAILED") from None
        raw_usage = invocation.usage
        if not isinstance(raw_usage, ProviderUsage):
            raise AgentProviderResponseError("provider usage metadata is missing")
        return _parse_turn(invocation.raw_output, raw_usage)


def _parse_turn(raw_output: str, usage: ProviderUsage) -> ProviderTurn:
    try:
        value = json.loads(raw_output)
    except (TypeError, ValueError):
        raise AgentProviderResponseError("provider turn is not valid JSON") from None
    required = {
        "schema_version",
        "phase_complete",
        "tool_calls",
        "phase_output",
        "final_output",
        "requested_outcome",
    }
    if (
        not isinstance(value, dict)
        or set(value) != required
        or value.get("schema_version") != "ai.agent-provider-turn.v1"
        or type(value.get("phase_complete")) is not bool
        or not isinstance(value.get("tool_calls"), list)
    ):
        raise AgentProviderResponseError("provider turn contract is invalid")

    tool_calls: list[ToolCallRequest] = []
    for call in value["tool_calls"]:
        if (
            not isinstance(call, dict)
            or set(call) != {"tool_id", "input"}
            or not isinstance(call["tool_id"], str)
            or not isinstance(call["input"], Mapping)
        ):
            raise AgentProviderResponseError("provider tool request is invalid")
        tool_calls.append(ToolCallRequest(call["tool_id"], dict(call["input"])))

    phase_output = value["phase_output"]
    final_output = value["final_output"]
    if phase_output is not None and not isinstance(phase_output, Mapping):
        raise AgentProviderResponseError("provider phase output is invalid")
    if final_output is not None and not isinstance(final_output, Mapping):
        raise AgentProviderResponseError("provider final output is invalid")
    raw_outcome = value["requested_outcome"]
    if raw_outcome is None:
        outcome = None
    else:
        try:
            outcome = TerminalOutcome(raw_outcome)
        except (TypeError, ValueError):
            raise AgentProviderResponseError("provider outcome is invalid") from None
    return ProviderTurn(
        phase_complete=value["phase_complete"],
        usage=ModelUsage(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost=usage.cost,
        ),
        tool_calls=tuple(tool_calls),
        phase_output=dict(phase_output) if phase_output is not None else None,
        final_output=dict(final_output) if final_output is not None else None,
        requested_outcome=outcome,
    )


__all__ = ["AgentProviderResponseError", "GatewayAgentProvider"]
