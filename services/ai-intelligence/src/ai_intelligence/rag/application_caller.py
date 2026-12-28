"""Server-bound RCA retrieval-to-orchestrator caller.

The application supplies an exact request and server-owned task policy. This
caller resolves documentary context under the configured rights-bound retrieval
profile, then forwards it as explicitly untrusted data through the existing
orchestrator. It does not accept client-selected profiles or caller-authored
citation context.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from ai_intelligence.orchestrator import (
    AgentBudgetProfile,
    AgentRunRequest,
    AgentRunResult,
    AgentTaskPolicy,
    DeterministicOrchestrator,
)

from .access import PolicyBoundRetriever
from .prompt_context import RcaProviderContext, retrieve_rca_provider_context
from .provenance import CitationResolver
from .retrieval import DenseEncoder, RetrievalProfile, SparseVocabulary


class RcaDocumentaryContextSource(Protocol):
    """Server-owned retrieval binding for one immutable corpus/profile pair."""

    def retrieve(self, *, query: str, as_of: datetime) -> RcaProviderContext: ...


@dataclass(frozen=True, slots=True)
class BoundRcaDocumentaryContextSource:
    """Concrete rights-bound retrieval adapter for one server-selected profile."""

    retriever: PolicyBoundRetriever
    profile: RetrievalProfile
    vocabulary: SparseVocabulary
    encoder: DenseEncoder | None
    citation_resolver: CitationResolver

    def retrieve(self, *, query: str, as_of: datetime) -> RcaProviderContext:
        return retrieve_rca_provider_context(
            retriever=self.retriever,
            profile=self.profile,
            vocabulary=self.vocabulary,
            encoder=self.encoder,
            as_of=as_of,
            query=query,
            citation_resolver=self.citation_resolver,
        )


@dataclass(frozen=True, slots=True)
class RcaProviderCaller:
    """Resolve server-bound retrieval before invoking the existing orchestrator."""

    context_source: RcaDocumentaryContextSource
    orchestrator: DeterministicOrchestrator
    task_policy: AgentTaskPolicy
    budget: AgentBudgetProfile
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    async def execute(
        self,
        request: AgentRunRequest,
        *,
        retrieval_query: str,
    ) -> AgentRunResult:
        """Run RCA with current eligible documentary data and fixed server policy.

        The request may contain operational context resolved by trusted service
        adapters. Documentary context is always added here and cannot be supplied
        by the caller. Retrieval errors fail the invocation; no unfiltered or
        retrieval-free fallback is used.
        """
        if (
            request.tool_context.task_type != "ROOT_CAUSE_ANALYSIS"
            or self.task_policy.task_type != "ROOT_CAUSE_ANALYSIS"
        ):
            raise ValueError("RCA_PROVIDER_CALLER_TASK_TYPE_MISMATCH")
        if (
            not isinstance(retrieval_query, str)
            or not retrieval_query.strip()
            or len(retrieval_query) > 2000
        ):
            raise ValueError("RCA_RETRIEVAL_QUERY_INVALID")
        if "documentary_context" in request.input_context:
            raise ValueError("RCA_DOCUMENTARY_CONTEXT_IS_SERVER_OWNED")

        as_of = self.clock()
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("RCA_RETRIEVAL_CLOCK_MUST_BE_TIMEZONE_AWARE")
        context = self.context_source.retrieve(
            query=retrieval_query,
            as_of=as_of.astimezone(UTC),
        )
        input_context: dict[str, Any] = dict(request.input_context)
        input_context["documentary_context"] = context.provider_input()
        bound_request = AgentRunRequest(
            agent_run_id=request.agent_run_id,
            tool_context=request.tool_context,
            input_context=input_context,
        )
        return await self.orchestrator.execute(
            bound_request,
            self.task_policy,
            self.budget,
        )


__all__ = [
    "BoundRcaDocumentaryContextSource",
    "RcaDocumentaryContextSource",
    "RcaProviderCaller",
]
