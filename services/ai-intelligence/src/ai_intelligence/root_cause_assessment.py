"""Validated, evidence-bound RCA output and Vision observation intake.

This module validates provider-authored hypotheses against evidence records
assembled from trusted source adapters. It does not infer facts from missing or
failed tools, and it grants no command or execution authority.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker

from ai_intelligence.rag.citation_validation import ResolvedDocumentaryEvidenceSet
from ai_intelligence.rag.evidence import evidence_payload

_ASSESSMENT_SCHEMA_V1 = Path(
    "services/ai-intelligence/contracts/v1/root-cause-assessment.v1.schema.json"
)
_ASSESSMENT_SCHEMA_V2 = Path(
    "services/ai-intelligence/contracts/v2/root-cause-assessment.v2.schema.json"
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
    assessment_id: str | None = None,
    created_at: datetime | None = None,
) -> dict[str, Any]:
    """Build the unchanged v1 operational-only RCA contract."""
    return _build_assessment(
        incident_id=incident_id,
        world_id=world_id,
        base_revision=base_revision,
        evidence=evidence,
        hypotheses=hypotheses,
        evidence_gaps=evidence_gaps,
        conflicts=conflicts,
        assessment_id=assessment_id,
        created_at=created_at,
        contract_version="ai.root-cause-assessment.v1",
        documentary_evidence=None,
    )


def build_assessment_v2(
    *,
    incident_id: str,
    world_id: str,
    base_revision: str,
    evidence: Sequence[Mapping[str, Any]],
    documentary_evidence: ResolvedDocumentaryEvidenceSet | None = None,
    hypotheses: Sequence[Mapping[str, Any]],
    evidence_gaps: Sequence[Mapping[str, Any]] = (),
    conflicts: Sequence[Mapping[str, Any]] = (),
    assessment_id: str | None = None,
    created_at: datetime | None = None,
) -> dict[str, Any]:
    """Build v2 with independently digested, resolved documentary EvidenceRefs."""
    return _build_assessment(
        incident_id=incident_id,
        world_id=world_id,
        base_revision=base_revision,
        evidence=evidence,
        hypotheses=hypotheses,
        evidence_gaps=evidence_gaps,
        conflicts=conflicts,
        assessment_id=assessment_id,
        created_at=created_at,
        contract_version="ai.root-cause-assessment.v2",
        documentary_evidence=documentary_evidence,
    )


def _build_assessment(
    *,
    incident_id: str,
    world_id: str,
    base_revision: str,
    evidence: Sequence[Mapping[str, Any]],
    hypotheses: Sequence[Mapping[str, Any]],
    evidence_gaps: Sequence[Mapping[str, Any]],
    conflicts: Sequence[Mapping[str, Any]],
    assessment_id: str | None,
    created_at: datetime | None,
    contract_version: Literal[
        "ai.root-cause-assessment.v1", "ai.root-cause-assessment.v2"
    ],
    documentary_evidence: ResolvedDocumentaryEvidenceSet | None,
) -> dict[str, Any]:
    """Bind a structured assessment to exactly the resolved evidence IDs supplied."""
    _require_text(incident_id, "incident_id")
    _require_text(world_id, "world_id")
    _require_text(base_revision, "base_revision")
    evidence_docs = [dict(item) for item in evidence]
    documentary_docs = (
        [evidence_payload(item) for item in documentary_evidence.evidence]
        if documentary_evidence is not None
        else []
    )
    hypothesis_docs = [dict(item) for item in hypotheses]
    gap_docs = [dict(item) for item in evidence_gaps]
    conflict_docs = [dict(item) for item in conflicts]
    known_ids: list[str] = []
    for item in evidence_docs:
        evidence_id = item.get("evidence_id")
        if not isinstance(evidence_id, str) or not evidence_id:
            raise AssessmentError("EVIDENCE_ID_REQUIRED")
        known_ids.append(evidence_id)
    if len(known_ids) != len(set(known_ids)):
        raise AssessmentError("EVIDENCE_ID_DUPLICATE")
    documentary_ids = [item["evidence_id"] for item in documentary_docs]
    if len(documentary_ids) != len(set(documentary_ids)) or set(known_ids) & set(
        documentary_ids
    ):
        raise AssessmentError("EVIDENCE_ID_DUPLICATE")
    if documentary_evidence is not None:
        stable_documentary = sorted(
            documentary_docs, key=lambda item: item["evidence_id"]
        )
        documentary_digest = hashlib.sha256(
            json.dumps(
                stable_documentary,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode()
        ).hexdigest()
        if documentary_digest != documentary_evidence.evidence_set_sha256:
            raise AssessmentError("DOCUMENTARY_EVIDENCE_SET_DIGEST_MISMATCH")
    if any(item.get("world_id") != world_id for item in evidence_docs):
        raise AssessmentError("EVIDENCE_WORLD_MISMATCH")
    allowed = set(known_ids) | set(documentary_ids)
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
        if hypothesis_docs and (evidence_docs or documentary_docs)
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
        json.dumps(stable_evidence, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    timestamp = created_at or datetime.now(UTC)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise AssessmentError("CREATED_AT_MUST_BE_TIMEZONE_AWARE")
    result = {
        "contract_version": contract_version,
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
    if documentary_evidence is not None:
        result["documentary_evidence"] = documentary_docs
        result["documentary_evidence_set_sha256"] = (
            documentary_evidence.evidence_set_sha256
        )
    schema_path = (
        _ASSESSMENT_SCHEMA_V1
        if contract_version == "ai.root-cause-assessment.v1"
        else _ASSESSMENT_SCHEMA_V2
    )
    errors = list(_schema_validator(schema_path).iter_errors(result))
    if errors:
        raise AssessmentError("ROOT_CAUSE_ASSESSMENT_CONTRACT_INVALID")
    return result


def validate_persisted_assessment_binding(
    payload: object, *, expected_world_id: str
) -> None:
    """Validate a stored RCA payload before returning it through AgentRun read.

    Generic AgentRun outputs remain generic. When an output identifies itself as
    ``ai.root-cause-assessment.v1``, validate the complete existing contract and
    require its world to match the authenticated persisted-row query context.
    """
    if not isinstance(payload, Mapping):
        raise AssessmentError("ROOT_CAUSE_ASSESSMENT_CONTRACT_INVALID")
    contract_version = payload.get("contract_version")
    if not isinstance(contract_version, str):
        raise AssessmentError("ROOT_CAUSE_ASSESSMENT_CONTRACT_INVALID")
    schema_path = {
        "ai.root-cause-assessment.v1": _ASSESSMENT_SCHEMA_V1,
        "ai.root-cause-assessment.v2": _ASSESSMENT_SCHEMA_V2,
    }.get(contract_version)
    if schema_path is None:
        raise AssessmentError("ROOT_CAUSE_ASSESSMENT_CONTRACT_INVALID")
    errors = list(_schema_validator(schema_path).iter_errors(dict(payload)))
    if errors:
        raise AssessmentError("ROOT_CAUSE_ASSESSMENT_CONTRACT_INVALID")
    if payload.get("world_id") != expected_world_id:
        raise AssessmentError("ROOT_CAUSE_ASSESSMENT_WORLD_MISMATCH")
    _validate_assessment_bindings(payload)


def _evidence_set_sha256(records: Sequence[Mapping[str, Any]]) -> str:
    stable = sorted(records, key=lambda item: item["evidence_id"])
    return hashlib.sha256(
        json.dumps(
            stable,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def seal_assessment_evidence_digests(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Compute authoritative server-side SHA-256 digests for v2 assessment evidence sets."""
    sealed = dict(payload)
    evidence = sealed.get("evidence")
    if isinstance(evidence, list) and all(
        isinstance(item, Mapping) and isinstance(item.get("evidence_id"), str)
        for item in evidence
    ):
        sealed["evidence_set_sha256"] = _evidence_set_sha256(evidence)
    documentary = sealed.get("documentary_evidence")
    if isinstance(documentary, list) and all(
        isinstance(item, Mapping) and isinstance(item.get("evidence_id"), str)
        for item in documentary
    ):
        sealed["documentary_evidence_set_sha256"] = _evidence_set_sha256(documentary)
    return sealed


def _validate_assessment_bindings(payload: Mapping[str, Any]) -> None:
    """Recheck set digests and all assessment evidence references on read."""
    evidence = payload.get("evidence")
    documentary = payload.get("documentary_evidence", [])
    if ("documentary_evidence" in payload) != (
        "documentary_evidence_set_sha256" in payload
    ):
        raise AssessmentError("ROOT_CAUSE_ASSESSMENT_BINDING_INVALID")
    if not isinstance(evidence, list) or not isinstance(documentary, list):
        raise AssessmentError("ROOT_CAUSE_ASSESSMENT_BINDING_INVALID")
    for records, digest_field in (
        (evidence, "evidence_set_sha256"),
        (documentary, "documentary_evidence_set_sha256"),
    ):
        if (
            not records
            and digest_field not in payload
            and digest_field.startswith("documentary_")
        ):
            continue
        if payload.get(digest_field) != _evidence_set_sha256(records):
            raise AssessmentError("ROOT_CAUSE_ASSESSMENT_DIGEST_MISMATCH")
    ids = [item["evidence_id"] for item in (*evidence, *documentary)]
    if len(ids) != len(set(ids)):
        raise AssessmentError("ROOT_CAUSE_ASSESSMENT_BINDING_INVALID")
    known = set(ids)
    for hypothesis in payload.get("hypotheses", []):
        refs = (
            *hypothesis["supporting_evidence_ids"],
            *hypothesis["counter_evidence_ids"],
        )
        if any(ref not in known for ref in refs):
            raise AssessmentError("ROOT_CAUSE_ASSESSMENT_BINDING_INVALID")
    for conflict in payload.get("conflicts", []):
        if any(ref not in known for ref in conflict["evidence_ids"]):
            raise AssessmentError("ROOT_CAUSE_ASSESSMENT_BINDING_INVALID")
