"""Validated, evidence-bound RCA output and Vision observation intake.

This module validates provider-authored hypotheses against evidence records
assembled from trusted source adapters. It does not infer facts from missing or
failed tools, and it grants no command or execution authority.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker

from ai_intelligence.rag.provenance import CitationResolver, DocumentaryCitation
from ai_intelligence.rag.retrieval import RetrievalError

_ASSESSMENT_SCHEMA = Path(
    "services/ai-intelligence/contracts/v1/root-cause-assessment.v1.schema.json"
)
_OBSERVATION_SCHEMA = Path(
    "services/vision-service/contracts/v1/inspection-observation.v1.schema.json"
)
_SOURCE_TYPES = frozenset(
    {
        "CORE_FACT",
        "SIMULATOR_OPERATIONAL",
        "VISION_OBSERVATION",
        "GENEALOGY_RECORD",
        "TELEMETRY_SUMMARY",
        "MAINTENANCE_RECORD",
        "TWIN_PROJECTION",
    }
)


class AssessmentError(ValueError):
    """The RCA record or one of its evidence bindings is invalid."""


def _schema_validator(path: Path) -> Draft202012Validator:
    repository = Path(__file__).resolve().parents[4]
    candidates = (
        path,
        repository / path,
        Path("/app") / path,
    )
    for candidate in candidates:
        try:
            schema = json.loads(candidate.read_text(encoding="utf-8"))
        except OSError:
            continue
        return Draft202012Validator(schema, format_checker=FormatChecker())
    raise AssessmentError("CONTRACT_SCHEMA_UNAVAILABLE")


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise AssessmentError(f"{field}: nonblank text required")
    return value


def map_inspection_observation(
    payload: Mapping[str, Any], *, expected_world_id: str
) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    """Map a valid immutable Vision observation to one operational evidence record.

    NOT_EVALUATED remains a gap and never becomes evidence of no defect. The
    adapter copies producer identities and does not accept Oracle or disposition
    fields because the merged Vision schema rejects unknown payload fields.
    """
    validator = _schema_validator(_OBSERVATION_SCHEMA)
    if list(validator.iter_errors(payload)):
        raise AssessmentError("VISION_OBSERVATION_CONTRACT_INVALID")
    context = payload["context"]
    if context["world_id"] != expected_world_id:
        raise AssessmentError("VISION_OBSERVATION_WORLD_MISMATCH")
    if payload["outcome"] == "NOT_EVALUATED":
        return None, {
            "source_type": "VISION_OBSERVATION",
            "status": "NOT_EVALUATED",
            "reason": "Vision recorded that the input could not be evaluated",
        }
    observed_at = payload["inference"]["completed_at"]
    pipeline = payload["pipeline_identity"]["output_schema_version"]
    outcome = payload["outcome"]
    defects = payload["defects"]
    summary = (
        f"Vision perception outcome {outcome}; {len(defects)} defect candidate(s); "
        f"review_required={str(payload['review_required']).lower()}; "
        f"pipeline={pipeline}. This is an observation, not a quality disposition or cause."
    )
    return {
        "evidence_id": payload["observation_id"],
        "source_type": "VISION_OBSERVATION",
        "source_reference": f"vision.inspection-observation.v1/{payload['observation_id']}",
        "source_revision": payload["inspection_run_id"],
        "world_id": context["world_id"],
        "observed_at": observed_at,
        "summary": summary,
    }, None


def failed_source_gap(source_type: str, reason: str) -> dict[str, str]:
    """Represent a failed tool separately from observed evidence."""
    _require_text(source_type, "source_type")
    _require_text(reason, "reason")
    if source_type not in _SOURCE_TYPES:
        raise AssessmentError("SOURCE_TYPE_UNSUPPORTED")
    return {"source_type": source_type, "status": "FAILED", "reason": reason}


def build_assessment(
    *,
    incident_id: str,
    world_id: str,
    base_revision: str,
    evidence: Sequence[Mapping[str, Any]],
    hypotheses: Sequence[Mapping[str, Any]],
    evidence_gaps: Sequence[Mapping[str, Any]] = (),
    conflicts: Sequence[Mapping[str, Any]] = (),
    citation_resolver: CitationResolver | None = None,
    assessment_id: str | None = None,
    created_at: datetime | None = None,
) -> dict[str, Any]:
    """Bind a structured assessment to exactly the evidence IDs supplied."""
    _require_text(incident_id, "incident_id")
    _require_text(world_id, "world_id")
    _require_text(base_revision, "base_revision")
    evidence_docs = [dict(item) for item in evidence]
    hypothesis_docs = [dict(item) for item in hypotheses]
    gap_docs = [dict(item) for item in evidence_gaps]
    conflict_docs = [dict(item) for item in conflicts]
    known_ids: list[str] = []
    for item in evidence_docs:
        evidence_id = item.get("evidence_id")
        if not isinstance(evidence_id, str) or not evidence_id:
            raise AssessmentError("EVIDENCE_ID_REQUIRED")
        known_ids.append(evidence_id)
        if item.get("evidence_class") == "DOCUMENTARY":
            if citation_resolver is None:
                raise AssessmentError("DOCUMENTARY_CITATION_RESOLVER_REQUIRED")
            try:
                citation = DocumentaryCitation(
                    citation_id=evidence_id,
                    evidence_type="DOCUMENTARY",
                    corpus_version_id=_require_text(
                        item.get("corpus_version_id"), "corpus_version_id"
                    ),
                    document_version_id=_require_text(
                        item.get("document_version_id"), "document_version_id"
                    ),
                    chunk_id=_require_text(item.get("chunk_id"), "chunk_id"),
                    section_path=tuple(
                        _require_text(part, "section_path")
                        for part in item.get("section_path", ())
                    ),
                    source_location=_require_text(
                        item.get("source_location"), "source_location"
                    ),
                    content_sha256=_require_text(
                        item.get("content_sha256"), "content_sha256"
                    ),
                )
                citation_resolver.resolve_reference(citation)
                document_version = citation_resolver.resolve_document_version(
                    citation.document_version_id
                )
                retrieval_profile_id = _require_text(
                    item.get("retrieval_profile_id"), "retrieval_profile_id"
                )
                citation_resolver.require_retrieval_profile(retrieval_profile_id)
            except (TypeError, AssessmentError, RetrievalError) as error:
                raise AssessmentError("DOCUMENTARY_CITATION_UNRESOLVABLE") from error
            if (
                item.get("document_id") != document_version.document_id
                or item.get("authority_class") != document_version.authority_class
                or item.get("effective_status") != document_version.lifecycle.value
            ):
                raise AssessmentError("DOCUMENTARY_VERSION_METADATA_MISMATCH")
            relevance_score = item.get("relevance_score")
            if (
                isinstance(relevance_score, bool)
                or not isinstance(relevance_score, int | float)
                or not math.isfinite(relevance_score)
            ):
                raise AssessmentError("DOCUMENTARY_RELEVANCE_SCORE_INVALID")
            excerpt = item.get("excerpt")
            if (
                not isinstance(excerpt, str)
                or hashlib.sha256(excerpt.encode("utf-8")).hexdigest()
                != citation.content_sha256
            ):
                raise AssessmentError("DOCUMENTARY_EXCERPT_MISMATCH")
    if len(known_ids) != len(set(known_ids)):
        raise AssessmentError("EVIDENCE_ID_DUPLICATE")
    if any(
        item.get("evidence_class") != "DOCUMENTARY" and item.get("world_id") != world_id
        for item in evidence_docs
    ):
        raise AssessmentError("EVIDENCE_WORLD_MISMATCH")
    allowed = set(known_ids)
    for hypothesis in hypothesis_docs:
        supporting = hypothesis.get("supporting_evidence_ids", ())
        counter = hypothesis.get("counter_evidence_ids", ())
        if (
            not isinstance(supporting, Sequence)
            or isinstance(supporting, str | bytes)
            or not isinstance(counter, Sequence)
            or isinstance(counter, str | bytes)
            or any(not isinstance(ref, str) for ref in (*supporting, *counter))
        ):
            raise AssessmentError("EVIDENCE_REFERENCE_LIST_INVALID")
        refs = (*supporting, *counter)
        if not refs:
            raise AssessmentError("HYPOTHESIS_EVIDENCE_REFERENCE_REQUIRED")
        if not supporting:
            raise AssessmentError("HYPOTHESIS_SUPPORTING_EVIDENCE_REQUIRED")
        if any(ref not in allowed for ref in refs):
            raise AssessmentError("EVIDENCE_REFERENCE_UNKNOWN")
        if set(supporting) & set(counter):
            raise AssessmentError("EVIDENCE_CANNOT_SUPPORT_AND_COUNTER")
    ranks: list[int] = []
    for hypothesis in hypothesis_docs:
        rank = hypothesis.get("rank")
        if type(rank) is not int:
            raise AssessmentError("HYPOTHESIS_RANK_INVALID")
        ranks.append(rank)
    if hypothesis_docs and sorted(ranks) != list(range(1, len(hypothesis_docs) + 1)):
        raise AssessmentError("HYPOTHESIS_RANKS_MUST_BE_CONTIGUOUS")
    hypothesis_docs.sort(key=lambda item: item["rank"])
    for conflict in conflict_docs:
        refs = conflict.get("evidence_ids", ())
        if (
            not isinstance(refs, Sequence)
            or isinstance(refs, str | bytes)
            or any(not isinstance(ref, str) or ref not in allowed for ref in refs)
        ):
            raise AssessmentError("CONFLICT_EVIDENCE_REFERENCE_UNKNOWN")
    status: Literal["ASSESSMENT_READY", "INSUFFICIENT_EVIDENCE"] = (
        "ASSESSMENT_READY"
        if hypothesis_docs and evidence_docs
        else "INSUFFICIENT_EVIDENCE"
    )
    if status == "INSUFFICIENT_EVIDENCE":
        hypothesis_docs = []
        if not gap_docs:
            gap_docs.append(
                {
                    "source_type": "RCA_EVIDENCE_SET",
                    "status": "MISSING",
                    "reason": "No usable observations were available to support an assessment",
                }
            )
    stable_evidence = sorted(evidence_docs, key=lambda item: item["evidence_id"])
    evidence_digest = hashlib.sha256(
        json.dumps(
            stable_evidence,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()
    timestamp = created_at or datetime.now(UTC)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise AssessmentError("CREATED_AT_MUST_BE_TIMEZONE_AWARE")
    result = {
        "contract_version": "ai.root-cause-assessment.v1",
        "assessment_id": assessment_id or str(uuid4()),
        "incident_id": incident_id,
        "world_id": world_id,
        "base_revision": base_revision,
        "evidence_set_sha256": evidence_digest,
        "status": status,
        "hypotheses": hypothesis_docs,
        "evidence": stable_evidence,
        "evidence_gaps": gap_docs,
        "conflicts": conflict_docs,
        "created_at": timestamp.astimezone(UTC).isoformat().replace("+00:00", "Z"),
    }
    errors = list(_schema_validator(_ASSESSMENT_SCHEMA).iter_errors(result))
    if errors:
        raise AssessmentError("ROOT_CAUSE_ASSESSMENT_CONTRACT_INVALID")
    return result
