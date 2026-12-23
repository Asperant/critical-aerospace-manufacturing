"""Validate documentary Evidence values against canonical RAG provenance.

This is a typed tooling boundary for retrieval and evaluation. It does not
change the RootCauseAssessment v1 envelope or establish source acceptance.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from cap_rag_corpus_registry.records import CorpusVersionRecord
from jsonschema import Draft202012Validator, FormatChecker

from ai_intelligence.rag.evidence import DocumentaryEvidence, evidence_payload
from ai_intelligence.rag.provenance import CitationResolver, DocumentaryCitation
from ai_intelligence.rag.retrieval import RetrievalError, RetrievalMode

_EVIDENCE_SCHEMA = Path("services/ai-intelligence/contracts/v1/evidence.v1.schema.json")


def _evidence_validator() -> Draft202012Validator:
    repository = Path(__file__).resolve().parents[5]
    candidates = (
        _EVIDENCE_SCHEMA,
        repository / _EVIDENCE_SCHEMA,
        Path("/app") / _EVIDENCE_SCHEMA,
    )
    for candidate in candidates:
        try:
            schema = json.loads(candidate.read_text(encoding="utf-8"))
        except OSError:
            continue
        return Draft202012Validator(schema, format_checker=FormatChecker())
    raise RetrievalError("documentary evidence contract is unavailable")


@dataclass(frozen=True, slots=True)
class ResolvedDocumentaryEvidenceSet:
    """Canonical, typed documentary evidence for retrieval/evaluation tooling.

    The digest is a deterministic content binding, not a signature, rights
    decision, source-acceptance record, or RCA contract envelope.
    """

    corpus_version_id: str
    evidence: tuple[DocumentaryEvidence, ...]
    evidence_set_sha256: str

    def __post_init__(self) -> None:
        if not self.corpus_version_id.strip() or not self.evidence:
            raise RetrievalError("resolved documentary evidence set is incomplete")
        payloads = tuple(evidence_payload(item) for item in self.evidence)
        if any(
            item.citation.corpus_version_id != self.corpus_version_id
            for item in self.evidence
        ):
            raise RetrievalError("documentary evidence set mixes CorpusVersions")
        if len({item.evidence_id for item in self.evidence}) != len(self.evidence):
            raise RetrievalError("documentary evidence ids must be unique")
        expected = _digest(payloads)
        if self.evidence_set_sha256 != expected:
            raise RetrievalError("documentary evidence digest does not match contents")


def validate_documentary_evidence_set(
    payloads: Sequence[Mapping[str, Any]],
    *,
    corpus: CorpusVersionRecord,
    resolver: CitationResolver,
) -> ResolvedDocumentaryEvidenceSet:
    """Resolve untrusted documentary payloads into canonical typed evidence.

    ``resolver`` must be composed with the exact corpus's complete canonical
    DocumentVersion set, canonical chunks, and explicitly selected
    RetrievalProfile identities. Pending candidate sources are not read here.
    """
    if not payloads:
        raise RetrievalError("documentary evidence set must not be empty")
    validator = _evidence_validator()
    resolved: list[DocumentaryEvidence] = []
    for payload in payloads:
        if list(validator.iter_errors(dict(payload))):
            raise RetrievalError("documentary evidence contract is invalid")
        if payload.get("evidence_class") != "DOCUMENTARY":
            raise RetrievalError("operational evidence is not documentary evidence")
        try:
            citation = DocumentaryCitation(
                citation_id=_text(payload, "evidence_id"),
                evidence_type="DOCUMENTARY",
                corpus_version_id=_text(payload, "corpus_version_id"),
                document_version_id=_text(payload, "document_version_id"),
                chunk_id=_text(payload, "chunk_id"),
                section_path=tuple(
                    _text({"part": part}, "part")
                    for part in cast(list[object], payload["section_path"])
                ),
                source_location=_text(payload, "source_location"),
                content_sha256=_text(payload, "content_sha256"),
            )
            resolver.resolve_reference(citation)
            document = resolver.resolve_document_version(citation.document_version_id)
            resolver.require_retrieval_profile(_text(payload, "retrieval_profile_id"))
        except (KeyError, TypeError, RetrievalError) as error:
            raise RetrievalError(
                "documentary evidence reference is unresolved"
            ) from error
        if citation.corpus_version_id != corpus.corpus_version_id:
            raise RetrievalError(
                "documentary evidence is bound to a different CorpusVersion"
            )
        if (
            payload.get("document_id") != document.document_id
            or payload.get("authority_class") != document.authority_class
            or payload.get("effective_status") != document.lifecycle.value
        ):
            raise RetrievalError(
                "documentary evidence differs from canonical DocumentVersion"
            )
        try:
            resolved.append(
                DocumentaryEvidence(
                    citation=citation,
                    document_version=document,
                    retrieval_method=RetrievalMode(_text(payload, "retrieval_method")),
                    retrieval_profile_id=_text(payload, "retrieval_profile_id"),
                    rank=cast(int, payload["rank"]),
                    relevance_score=cast(float, payload["relevance_score"]),
                    excerpt=_text(payload, "excerpt"),
                )
            )
        except (KeyError, TypeError, ValueError, RetrievalError) as error:
            raise RetrievalError("documentary evidence values are invalid") from error
    resolved.sort(key=lambda item: item.evidence_id)
    immutable = tuple(resolved)
    return ResolvedDocumentaryEvidenceSet(
        corpus_version_id=corpus.corpus_version_id,
        evidence=immutable,
        evidence_set_sha256=_digest(
            tuple(evidence_payload(item) for item in immutable)
        ),
    )


def _text(payload: Mapping[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise RetrievalError(f"{field} must be nonblank text")
    return value


def _digest(payloads: Sequence[Mapping[str, Any]]) -> str:
    ordered = sorted(payloads, key=lambda item: cast(str, item["evidence_id"]))
    encoded = json.dumps(
        ordered, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
