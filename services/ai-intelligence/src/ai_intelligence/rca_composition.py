"""Server-owned RCA task policy and production caller composition."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import httpx
from cap_rag_corpus_registry.records import CorpusVersionRecord, KnowledgeChunkRecord
from cap_service_auth import ActorContextVerifier, ServiceTokenVerifier
from jsonschema import Draft202012Validator

from .application import AgentRunStore, RcaInvocationApplication
from .http_clients import (
    CORE_AUDIENCE,
    CoreRcaOperationalContextHttpClient,
    ScopedTokenIssuer,
)
from .orchestrator import (
    AgentBudgetProfile,
    AgentState,
    AgentTaskPolicy,
    DeterministicOrchestrator,
)
from .rag.access import PolicyBoundRetriever
from .rag.application_caller import (
    BoundRcaDocumentaryContextSource,
    RcaDocumentaryContextSource,
    RcaProviderCaller,
)
from .rag.provenance import CitationResolver
from .rag.retrieval import (
    DenseEncoder,
    QdrantRetriever,
    RetrievalMode,
    RetrievalProfile,
    SparseVocabulary,
)
from .rca_invocation import (
    BoundRcaInvocationHandler,
    OperationalContextSource,
)
from .tool_authorization import RequestScopedRunGrantBroker
from .world_context_v1 import SimulatorWorldContextReader, SimulatorWorldKindResolverV1

RCA_TASK_TYPE = "ROOT_CAUSE_ANALYSIS"
RCA_TOOL_POLICY_VERSION = "rca-run-tool-policy-v2"
ACTIVE_NASA_1974_CORPUS_VERSION_ID = (
    "cv_949e6a1b00017157be23d2123e26efac424d56bb1770c32b47c1ae679a2246c3"
)
ACTIVE_NASA_1974_DOCUMENT_VERSION_ID = (
    "dv_33f85534369f44eb396dd118564f427a43e9df73b2d19a9c41ee7cb8e8aab254"
)
ACTIVE_NASA_1974_COLLECTION_NAME = "rag-9ffc81ddb6a8892d45868a48"
ACTIVE_NASA_1974_RETRIEVAL_PROFILE_ID = (
    "rp_9d431b509380d73dc5afe2aa05990a6278e66674c6191011fed0124f21f191da"
)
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
    read_simulator_world_context: SimulatorWorldContextReader,
) -> BoundRcaInvocationHandler:
    """Bind server-owned RCA policy to Simulator-authoritative world context."""
    return BoundRcaInvocationHandler(
        caller=caller,
        grant_broker=grant_broker,
        resolve_operational_context=resolve_operational_context,
        resolve_world_kind=SimulatorWorldKindResolverV1(read_simulator_world_context),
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
    read_simulator_world_context: SimulatorWorldContextReader,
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
        read_simulator_world_context=read_simulator_world_context,
    )
    return RcaInvocationApplication(
        service_verifier=service_verifier,
        actor_verifier=actor_verifier,
        store=store,
        request_validator=request_validator,
        handler=handler,
    )


def compose_core_rca_operational_context_client(
    *,
    core_base_url: str,
    credentials: ScopedTokenIssuer,
    trace_headers: Callable[[], Mapping[str, str]] | None = None,
    http_client: httpx.AsyncClient | None = None,
    audience: str = CORE_AUDIENCE,
) -> CoreRcaOperationalContextHttpClient:
    """Compose the authenticated Core RCA operational-context HTTP client."""
    return CoreRcaOperationalContextHttpClient(
        base_url=core_base_url,
        credentials=credentials,
        audience=audience,
        trace_headers=trace_headers,
        http_client=http_client,
    )


def compose_active_rag_context_source(
    *,
    qdrant_client: Any,
    corpus: CorpusVersionRecord,
    canonical_chunks: tuple[KnowledgeChunkRecord, ...],
    vocabulary: SparseVocabulary,
    encoder: DenseEncoder,
    collection_name: str = ACTIVE_NASA_1974_COLLECTION_NAME,
    expected_corpus_version_id: str = ACTIVE_NASA_1974_CORPUS_VERSION_ID,
    expected_profile_id: str = ACTIVE_NASA_1974_RETRIEVAL_PROFILE_ID,
    top_k: int = 5,
    candidate_k: int = 20,
) -> BoundRcaDocumentaryContextSource:
    """Bind the verified active RAG retrieval profile into RCA documentary context."""
    if corpus.corpus_version_id != expected_corpus_version_id:
        raise ValueError(
            f"RAG corpus_version_id mismatch: {corpus.corpus_version_id} != {expected_corpus_version_id}"
        )
    profile = RetrievalProfile(
        corpus_version_id=corpus.corpus_version_id,
        collection_name=collection_name,
        mode=RetrievalMode.HYBRID,
        sparse_vocabulary_id=vocabulary.vocabulary_id,
        dense_model_id=encoder.model_id,
        dense_model_version=encoder.model_version,
        dense_dimensions=encoder.dimensions,
        top_k=top_k,
        candidate_k=candidate_k,
    )
    if profile.profile_id != expected_profile_id:
        raise ValueError(
            f"RAG retrieval profile_id mismatch: {profile.profile_id} != {expected_profile_id}"
        )
    return BoundRcaDocumentaryContextSource(
        retriever=PolicyBoundRetriever(QdrantRetriever(qdrant_client)),
        profile=profile,
        vocabulary=vocabulary,
        encoder=encoder,
        citation_resolver=CitationResolver(
            corpus=corpus,
            canonical_chunks=canonical_chunks,
        ),
    )


def compose_rca_application_with_core_client(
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
    core_base_url: str,
    core_credentials: ScopedTokenIssuer,
    read_simulator_world_context: SimulatorWorldContextReader,
    trace_headers: Callable[[], Mapping[str, str]] | None = None,
    core_http_client: httpx.AsyncClient | None = None,
) -> tuple[RcaInvocationApplication, CoreRcaOperationalContextHttpClient]:
    """Compose RCA v2 application wired to CoreRcaOperationalContextHttpClient."""
    core_client = compose_core_rca_operational_context_client(
        core_base_url=core_base_url,
        credentials=core_credentials,
        trace_headers=trace_headers,
        http_client=core_http_client,
    )
    app = compose_rca_application(
        repo_root=repo_root,
        service_verifier=service_verifier,
        actor_verifier=actor_verifier,
        store=store,
        request_validator=request_validator,
        context_source=context_source,
        orchestrator=orchestrator,
        budget=budget,
        grant_broker=grant_broker,
        resolve_operational_context=core_client.resolve,
        read_simulator_world_context=read_simulator_world_context,
    )
    return app, core_client


__all__ = [
    "ACTIVE_NASA_1974_COLLECTION_NAME",
    "ACTIVE_NASA_1974_CORPUS_VERSION_ID",
    "ACTIVE_NASA_1974_DOCUMENT_VERSION_ID",
    "ACTIVE_NASA_1974_RETRIEVAL_PROFILE_ID",
    "RCA_ALLOWED_TOOL_IDS",
    "RCA_PHASES",
    "RCA_TASK_TYPE",
    "RCA_TOOL_POLICY_VERSION",
    "compose_active_rag_context_source",
    "compose_bound_rca_handler",
    "compose_core_rca_operational_context_client",
    "compose_rca_application",
    "compose_rca_application_with_core_client",
    "compose_rca_provider_caller",
    "rca_task_policy",
]
