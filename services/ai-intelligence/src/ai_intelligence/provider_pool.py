"""Quota-aware provider selection at the start of one immutable AgentRun."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .agent_provider_gateway import GatewayAgentProvider
from .orchestrator import (
    AgentBudgetProfile,
    AgentRunRequest,
    AgentTaskPolicy,
    OrchestrationError,
    ProviderRequest,
    RunProviderSelector,
)

QuotaWait = Callable[[int], float]


class ProviderPoolUnavailable(OrchestrationError):
    """No configured free-tier provider can accept this run's first turn."""

    def __init__(self) -> None:
        super().__init__("PROVIDER_POOL_UNAVAILABLE")


@dataclass(frozen=True, slots=True)
class ProviderPoolCandidate:
    """One provider/model with quota state owned by that exact candidate."""

    provider: GatewayAgentProvider
    quota_wait_seconds: QuotaWait
    max_wait_seconds: float = 0.0

    def __post_init__(self) -> None:
        if not callable(self.quota_wait_seconds):
            raise ValueError("candidate quota availability is required")
        if not math.isfinite(self.max_wait_seconds) or self.max_wait_seconds < 0:
            raise ValueError("candidate max wait must be finite and non-negative")
        if (
            self.provider.behavior_bundle.provider
            != self.provider.llm_provider.identity
        ):
            raise ValueError("candidate provider identity is not bound to its behavior")


@dataclass(frozen=True, slots=True)
class QuotaAwareRunProviderSelector(RunProviderSelector):
    """Pick one candidate before phase one and keep it for the whole run.

    Candidate order is stable configuration order. Selection uses a conservative
    first-turn estimate plus the run's full output budget. Once returned, this
    selector is no longer consulted during that AgentRun; provider failure ends
    the run and any fallback must use a new tracked AgentRun.
    """

    candidates: tuple[ProviderPoolCandidate, ...]

    def __init__(self, candidates: Sequence[ProviderPoolCandidate]) -> None:
        ordered = tuple(candidates)
        identities = tuple(
            (
                item.provider.llm_provider.identity.provider_id,
                item.provider.llm_provider.identity.model_id,
            )
            for item in ordered
        )
        if not ordered or len(set(identities)) != len(identities):
            raise ValueError("provider pool requires unique provider/model candidates")
        object.__setattr__(self, "candidates", ordered)

    def select(
        self,
        request: AgentRunRequest,
        task_policy: AgentTaskPolicy,
        budget_profile: AgentBudgetProfile,
    ) -> GatewayAgentProvider:
        if not task_policy.phases:
            raise ProviderPoolUnavailable()
        first_turn = ProviderRequest(
            agent_run_id=request.agent_run_id,
            task_type=task_policy.task_type,
            phase=task_policy.phases[0],
            input_context=request.input_context,
            prior_phase_artifacts=(),
            phase_tool_results=(),
        )
        for candidate in self.candidates:
            try:
                estimated = (
                    candidate.provider.estimate_input_tokens(first_turn)
                    + budget_profile.max_output_tokens
                )
                wait_seconds = candidate.quota_wait_seconds(estimated)
            except Exception:
                continue
            if (
                isinstance(wait_seconds, int | float)
                and not isinstance(wait_seconds, bool)
                and math.isfinite(float(wait_seconds))
                and 0 <= float(wait_seconds) <= candidate.max_wait_seconds
            ):
                return candidate.provider
        raise ProviderPoolUnavailable()


__all__ = [
    "ProviderPoolCandidate",
    "ProviderPoolUnavailable",
    "QuotaAwareRunProviderSelector",
]
