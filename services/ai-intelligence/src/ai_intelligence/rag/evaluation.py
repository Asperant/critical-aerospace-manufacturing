"""Reproducible RQ-1 retrieval ablation runner.

This module defines an execution lane, not an embedding/model decision. Every
enabled profile is bound to one canonical CorpusVersion and uses the policy
bound retriever so current rights/effectivity filters apply to every retrieval
arm. It stores rankings and metrics, never retrieved document text.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from ai_intelligence.rag.access import (
    PolicyBoundRetriever,
    RetrievalEligibilityPolicy,
)
from ai_intelligence.rag.retrieval import (
    DenseEncoder,
    RetrievalMode,
    RetrievalProfile,
    SparseVocabulary,
)


class AblationError(ValueError):
    """The experiment definition, input set, or retrieval binding is invalid."""


class AblationArmId(StrEnum):
    NO_RETRIEVAL = "RAG-B0"
    SPARSE = "RAG-B1"
    DENSE = "RAG-B2"
    HYBRID = "RAG-B3"
    PROPOSED = "RAG-PROPOSED"


class ArmAvailability(StrEnum):
    AVAILABLE = "AVAILABLE"
    WAITING_DECISION = "WAITING_DECISION"


@dataclass(frozen=True, slots=True)
class RetrievalQuery:
    query_id: str
    text: str
    relevant_chunk_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.query_id.strip() or not self.text.strip():
            raise AblationError("query identity and text are required")
        if not self.relevant_chunk_ids:
            raise AblationError("each evaluation query needs reviewed relevance labels")
        if tuple(sorted(set(self.relevant_chunk_ids))) != self.relevant_chunk_ids:
            raise AblationError("relevant chunk identities must be sorted and unique")
        if any(not item.strip() for item in self.relevant_chunk_ids):
            raise AblationError("relevant chunk identities must be nonblank")


@dataclass(frozen=True, slots=True)
class RetrievalQuerySet:
    corpus_version_id: str
    queries: tuple[RetrievalQuery, ...]

    def __post_init__(self) -> None:
        if not self.corpus_version_id.strip() or not self.queries:
            raise AblationError("query set requires a CorpusVersion and queries")
        ids = tuple(query.query_id for query in self.queries)
        if ids != tuple(sorted(set(ids))):
            raise AblationError("query IDs must be a sorted unique tuple")

    def canonical_data(self) -> dict[str, Any]:
        return {
            "schema": "retrieval-query-set/v1",
            "corpus_version_id": self.corpus_version_id,
            "queries": [
                {
                    "query_id": query.query_id,
                    "text": query.text,
                    "relevant_chunk_ids": list(query.relevant_chunk_ids),
                }
                for query in self.queries
            ],
        }

    @property
    def sha256(self) -> str:
        encoded = json.dumps(
            self.canonical_data(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @property
    def query_set_id(self) -> str:
        return f"rqs_{self.sha256}"


@dataclass(frozen=True, slots=True)
class AblationArm:
    arm_id: AblationArmId
    retrieval_mode: RetrievalMode | None
    availability: ArmAvailability
    waiting_for: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.arm_id is AblationArmId.NO_RETRIEVAL:
            if self.retrieval_mode is not None:
                raise AblationError("RAG-B0 cannot have a retrieval mode")
        elif self.retrieval_mode is None:
            raise AblationError("retrieval arms require a retrieval mode")
        if self.availability is ArmAvailability.AVAILABLE and self.waiting_for:
            raise AblationError("available arms cannot have unresolved decisions")
        if (
            self.availability is ArmAvailability.WAITING_DECISION
            and not self.waiting_for
        ):
            raise AblationError("decision-blocked arms require explicit missing inputs")


@dataclass(frozen=True, slots=True)
class RetrievalAblationPlan:
    corpus_version_id: str
    top_k: int
    arms: tuple[AblationArm, ...]
    schema: str = "retrieval-ablation/v1"

    def __post_init__(self) -> None:
        if self.schema != "retrieval-ablation/v1":
            raise AblationError("unsupported retrieval ablation schema")
        if not self.corpus_version_id.strip() or self.top_k <= 0:
            raise AblationError("experiment requires a corpus and positive top_k")
        ids = tuple(arm.arm_id for arm in self.arms)
        if ids != tuple(AblationArmId):
            raise AblationError(
                "plan must list RAG-B0..B3 and RAG-PROPOSED exactly once"
            )


@dataclass(frozen=True, slots=True)
class RetrievalBinding:
    profile: RetrievalProfile
    vocabulary: SparseVocabulary
    encoder: DenseEncoder | None


@dataclass(frozen=True, slots=True)
class QueryMetrics:
    recall_at_k: float
    reciprocal_rank_at_k: float
    ndcg_at_k: float


def _metrics(ranked: Sequence[str], relevant: frozenset[str], k: int) -> QueryMetrics:
    top = tuple(ranked[:k])
    found = set(top) & relevant
    recall = len(found) / len(relevant)
    reciprocal_rank = next(
        (
            1.0 / index
            for index, chunk_id in enumerate(top, start=1)
            if chunk_id in relevant
        ),
        0.0,
    )
    dcg = sum(
        1.0 / math.log2(index + 1)
        for index, chunk_id in enumerate(top, 1)
        if chunk_id in relevant
    )
    ideal_count = min(len(relevant), k)
    ideal_dcg = sum(1.0 / math.log2(index + 1) for index in range(1, ideal_count + 1))
    return QueryMetrics(recall, reciprocal_rank, dcg / ideal_dcg if ideal_dcg else 0.0)


def _profile_ids(bindings: Mapping[AblationArmId, RetrievalBinding]) -> dict[str, str]:
    return {arm.value: binding.profile.profile_id for arm, binding in bindings.items()}


def run_retrieval_ablation(
    *,
    plan: RetrievalAblationPlan,
    query_set: RetrievalQuerySet,
    bindings: Mapping[AblationArmId, RetrievalBinding],
    retriever: PolicyBoundRetriever,
    eligibility: RetrievalEligibilityPolicy,
    source_revision: str,
) -> dict[str, Any]:
    """Run enabled arms against one reviewed query set and exact corpus.

    `PolicyBoundRetriever` is required here: callers cannot disable the
    current-rights/effectivity eligibility filter for a retrieval arm.
    """
    if not re.fullmatch(r"[0-9a-f]{40}", source_revision):
        raise AblationError("source_revision must be a full Git commit SHA")
    if plan.corpus_version_id != query_set.corpus_version_id:
        raise AblationError("plan and query set are bound to different CorpusVersions")

    specs = {arm.arm_id: arm for arm in plan.arms}
    expected_enabled = {
        arm_id
        for arm_id, spec in specs.items()
        if spec.availability is ArmAvailability.AVAILABLE
        and arm_id is not AblationArmId.NO_RETRIEVAL
    }
    if set(bindings) != expected_enabled:
        raise AblationError("bindings must match exactly the available retrieval arms")
    for arm_id, binding in bindings.items():
        if binding.profile.corpus_version_id != plan.corpus_version_id:
            raise AblationError(
                f"{arm_id.value} profile uses a different CorpusVersion"
            )
        if binding.profile.mode is not specs[arm_id].retrieval_mode:
            raise AblationError(f"{arm_id.value} profile has the wrong retrieval mode")
        if binding.profile.top_k != plan.top_k:
            raise AblationError("all retrieval profiles must use the plan's top_k")
        if binding.vocabulary.corpus_version_id != plan.corpus_version_id:
            raise AblationError(
                f"{arm_id.value} vocabulary uses a different CorpusVersion"
            )

    per_arm: dict[str, dict[str, Any]] = {}
    profile_ids = _profile_ids(bindings)
    for arm in plan.arms:
        arm_metrics: list[QueryMetrics] = []
        ranked_by_query: list[dict[str, Any]] = []
        if arm.availability is ArmAvailability.WAITING_DECISION:
            per_arm[arm.arm_id.value] = {
                "status": arm.availability.value,
                "waiting_for": list(arm.waiting_for),
                "profile_id": None,
            }
            continue
        binding = bindings.get(arm.arm_id)
        for query in query_set.queries:
            if arm.arm_id is AblationArmId.NO_RETRIEVAL:
                ranked: tuple[str, ...] = ()
            else:
                assert binding is not None
                result = retriever.retrieve(
                    query=query.text,
                    profile=binding.profile,
                    vocabulary=binding.vocabulary,
                    encoder=binding.encoder,
                    policy=eligibility,
                )
                ranked = tuple(
                    str(hit.payload["chunk_id"])
                    for hit in result.hits
                    if isinstance(hit.payload.get("chunk_id"), str)
                )
            measured = _metrics(ranked, frozenset(query.relevant_chunk_ids), plan.top_k)
            arm_metrics.append(measured)
            ranked_by_query.append(
                {
                    "query_id": query.query_id,
                    "ranked_chunk_ids": list(ranked),
                    "recall_at_k": measured.recall_at_k,
                    "reciprocal_rank_at_k": measured.reciprocal_rank_at_k,
                    "ndcg_at_k": measured.ndcg_at_k,
                }
            )
        count = len(arm_metrics)
        per_arm[arm.arm_id.value] = {
            "status": "EXECUTED",
            "profile_id": profile_ids.get(arm.arm_id.value),
            "query_count": count,
            "recall_at_k": sum(item.recall_at_k for item in arm_metrics) / count,
            "mrr_at_k": sum(item.reciprocal_rank_at_k for item in arm_metrics) / count,
            "ndcg_at_k": sum(item.ndcg_at_k for item in arm_metrics) / count,
            "queries": ranked_by_query,
        }

    payload: dict[str, Any] = {
        "schema": "retrieval-ablation-run/v1",
        "source_revision": source_revision,
        "corpus_version_id": plan.corpus_version_id,
        "query_set_id": query_set.query_set_id,
        "query_set_sha256": query_set.sha256,
        "top_k": plan.top_k,
        "eligibility_as_of": eligibility.as_of.isoformat(),
        "profile_ids": dict(sorted(profile_ids.items())),
        "arms": per_arm,
    }
    digest = hashlib.sha256(
        json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
    payload["run_id"] = f"rr_{digest}"
    return payload
