"""Bounded Recommendation and ActionProposal records for IC-AI-004.

Model output supplies recommendation content. World, revision, evidence and
policy metadata are copied from trusted run context by ``bind_recommendation``.
The result remains a proposal and carries no command or execution authority.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

_DECISIONS = frozenset(
    {
        "AUTO_ALLOWED",
        "HUMAN_REQUIRED",
        "DUAL_APPROVAL_REQUIRED",
        "DENIED",
        "BREAK_GLASS_ONLY",
    }
)
_LEVELS = frozenset({"L0", "L1", "L2", "L3", "L4"})
_RECOMMENDATION_TYPES = frozenset(
    {"CONTINUE", "HOLD", "ALTERNATE_RESOURCE", "MAINTENANCE", "REWORK"}
)
_SCHEMA_PATH = Path(
    "services/ai-intelligence/contracts/v1/recommendation.v1.schema.json"
)


def _text(value: object, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or value.upper() in {"UNKNOWN", "UNVERIFIABLE", "TBD", "TBD_BY_IMPLEMENTATION"}
    ):
        raise ValueError(f"{field} must be explicit nonblank text")
    return value


def _text_tuple(
    value: Sequence[str], field: str, *, allow_empty: bool
) -> tuple[str, ...]:
    if isinstance(value, str | bytes):
        raise ValueError(f"{field} must be a sequence of text references")
    items = tuple(_text(item, field) for item in value)
    if not allow_empty and not items:
        raise ValueError(f"{field} must not be empty")
    if len(items) != len(set(items)):
        raise ValueError(f"{field} must not contain duplicates")
    return tuple(sorted(items))


@dataclass(frozen=True, slots=True)
class RiskContext:
    """Trusted Action Catalog identity and policy risk variant."""

    action_id: str
    action_version: int
    variant: str | None

    def __post_init__(self) -> None:
        _text(self.action_id, "action_id")
        if type(self.action_version) is not int or self.action_version < 1:
            raise ValueError("action_version must be a positive integer")
        if self.variant is not None:
            _text(self.variant, "variant")

    def as_dict(self) -> dict[str, object]:
        return {
            "action_id": self.action_id,
            "action_version": self.action_version,
            "variant": self.variant,
        }


@dataclass(frozen=True, slots=True)
class AuthorityAssessment:
    """Attributable policy output; never inferred from model confidence."""

    policy_id: str
    policy_version: str
    authority_level: str | None
    decision: str
    reason_code: str
    hard_human_required: bool
    dual_approval_required: bool

    def __post_init__(self) -> None:
        _text(self.policy_id, "policy_id")
        _text(self.policy_version, "policy_version")
        _text(self.reason_code, "reason_code")
        if self.authority_level is not None and self.authority_level not in _LEVELS:
            raise ValueError("authority_level must be a canonical L0-L4 value")
        if self.decision not in _DECISIONS:
            raise ValueError("decision must be a canonical policy decision")
        if (
            type(self.hard_human_required) is not bool
            or type(self.dual_approval_required) is not bool
        ):
            raise ValueError("approval requirements must be booleans")

    def as_dict(self) -> dict[str, object]:
        return {
            "policy_id": self.policy_id,
            "policy_version": self.policy_version,
            "authority_level": self.authority_level,
            "decision": self.decision,
            "reason_code": self.reason_code,
            "hard_human_required": self.hard_human_required,
            "dual_approval_required": self.dual_approval_required,
        }


@dataclass(frozen=True, slots=True)
class ProposalContext:
    """Trusted proposal-time binding assembled outside provider output."""

    world_id: str
    base_revision: str
    evidence_refs: tuple[str, ...]
    action_kind: str
    risk_context: RiskContext
    authority_assessment: AuthorityAssessment

    def __post_init__(self) -> None:
        _text(self.world_id, "world_id")
        _text(self.base_revision, "base_revision")
        refs = _text_tuple(self.evidence_refs, "evidence_refs", allow_empty=False)
        if refs != self.evidence_refs:
            object.__setattr__(self, "evidence_refs", refs)
        if self.action_kind not in _RECOMMENDATION_TYPES:
            raise ValueError("action_kind must be in the typed proposal vocabulary")
        if not isinstance(self.risk_context, RiskContext):
            raise ValueError("risk_context must be trusted RiskContext")
        if not isinstance(self.authority_assessment, AuthorityAssessment):
            raise ValueError("authority_assessment must be trusted policy output")

    def as_dict(self) -> dict[str, object]:
        return {
            "world_id": self.world_id,
            "base_revision": self.base_revision,
            "evidence_refs": list(self.evidence_refs),
            "action_kind": self.action_kind,
            "risk_context": self.risk_context.as_dict(),
            "authority_assessment": self.authority_assessment.as_dict(),
        }


@dataclass(frozen=True, slots=True)
class RecommendationDraft:
    """Provider-controlled content, with binding and authority fields excluded."""

    incident_id: str
    recommendation_type: str
    target: Mapping[str, str]
    intent: str
    expected_benefit: str
    known_risks: tuple[str, ...]
    counter_evidence_refs: tuple[str, ...]
    unknowns: tuple[str, ...]
    confidence_context: str
    requires_simulation: bool
    requires_optimization: bool
    suggested_workflow: str | None

    def __post_init__(self) -> None:
        _text(self.incident_id, "incident_id")
        if self.recommendation_type not in _RECOMMENDATION_TYPES:
            raise ValueError(
                "recommendation_type is not in the typed proposal vocabulary"
            )
        _text(self.intent, "intent")
        _text(self.expected_benefit, "expected_benefit")
        _text(self.confidence_context, "confidence_context")
        if (
            type(self.requires_simulation) is not bool
            or type(self.requires_optimization) is not bool
        ):
            raise ValueError("simulation and optimization flags must be booleans")
        if self.suggested_workflow is not None:
            _text(self.suggested_workflow, "suggested_workflow")
        risks = _text_tuple(self.known_risks, "known_risks", allow_empty=True)
        counter = _text_tuple(
            self.counter_evidence_refs, "counter_evidence_refs", allow_empty=True
        )
        unknowns = _text_tuple(self.unknowns, "unknowns", allow_empty=True)
        object.__setattr__(self, "known_risks", risks)
        object.__setattr__(self, "counter_evidence_refs", counter)
        object.__setattr__(self, "unknowns", unknowns)
        if not isinstance(self.target, Mapping) or set(self.target) != {
            "entity_type",
            "entity_id",
        }:
            raise ValueError("target must contain only entity_type and entity_id")
        target = {
            "entity_type": _text(self.target["entity_type"], "target.entity_type"),
            "entity_id": _text(self.target["entity_id"], "target.entity_id"),
        }
        object.__setattr__(self, "target", target)

    @classmethod
    def from_mapping(cls, value: object) -> RecommendationDraft:
        fields = {
            "incident_id",
            "recommendation_type",
            "target",
            "intent",
            "expected_benefit",
            "known_risks",
            "counter_evidence_refs",
            "unknowns",
            "confidence_context",
            "requires_simulation",
            "requires_optimization",
            "suggested_workflow",
        }
        if not isinstance(value, Mapping) or set(value) != fields:
            raise ValueError("recommendation draft has missing or unsupported fields")
        for key in ("known_risks", "counter_evidence_refs", "unknowns"):
            if not isinstance(value[key], list):
                raise ValueError(f"{key} must be an array")
        return cls(
            incident_id=value["incident_id"],
            recommendation_type=value["recommendation_type"],
            target=value["target"],
            intent=value["intent"],
            expected_benefit=value["expected_benefit"],
            known_risks=tuple(value["known_risks"]),
            counter_evidence_refs=tuple(value["counter_evidence_refs"]),
            unknowns=tuple(value["unknowns"]),
            confidence_context=value["confidence_context"],
            requires_simulation=value["requires_simulation"],
            requires_optimization=value["requires_optimization"],
            suggested_workflow=value["suggested_workflow"],
        )


class FreshnessStatus(StrEnum):
    CURRENT = "CURRENT"
    STALE = "STALE"
    EXPIRED = "EXPIRED"


@dataclass(frozen=True, slots=True)
class FreshnessAssessment:
    status: FreshnessStatus
    reason_code: str


def _schema_validator(repo_root: Path) -> Draft202012Validator:
    path = repo_root / _SCHEMA_PATH
    try:
        schema = json.loads(path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
    except (OSError, json.JSONDecodeError, TypeError, ValidationError) as error:
        raise ValueError("IC-AI-004 recommendation schema is unavailable") from error
    return Draft202012Validator(
        schema, format_checker=Draft202012Validator.FORMAT_CHECKER
    )


def proposal_revision(action_proposal: Mapping[str, Any]) -> str:
    """Return a stable content revision for one immutable proposal revision."""
    material = {
        key: value
        for key, value in action_proposal.items()
        if key != "proposal_revision"
    }
    canonical = json.dumps(
        material, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_recommendation(value: object, *, repo_root: Path) -> Mapping[str, Any]:
    """Validate schema and cross-field bindings for a received recommendation."""
    if not isinstance(value, Mapping):
        raise ValueError("recommendation must be an object")
    validator = _schema_validator(repo_root)
    errors = sorted(
        validator.iter_errors(value), key=lambda error: list(error.absolute_path)
    )
    if errors:
        raise ValueError("recommendation does not satisfy IC-AI-004") from errors[0]
    proposal = value["action_proposal"]
    if proposal["recommendation_id"] != value["recommendation_id"]:
        raise ValueError("PROPOSAL_RECOMMENDATION_BINDING_MISMATCH")
    for field in (
        "world_id",
        "base_revision",
        "evidence_refs",
        "incident_id",
        "target",
        "expected_benefit",
        "requires_simulation",
        "requires_optimization",
    ):
        left = value[field]
        right = proposal[field]
        if field == "evidence_refs":
            left = sorted(left)
            right = sorted(right)
        if left != right:
            raise ValueError("PROPOSAL_CONTEXT_BINDING_MISMATCH")
    if proposal["supporting_evidence_refs"] != proposal["evidence_refs"]:
        raise ValueError("PROPOSAL_EVIDENCE_SET_MISMATCH")
    if proposal["counter_evidence_refs"] != value["counter_evidence_refs"]:
        raise ValueError("PROPOSAL_COUNTER_EVIDENCE_MISMATCH")
    if proposal["known_risks"] != value["risks"]:
        raise ValueError("PROPOSAL_RISK_MISMATCH")
    if proposal["uncertainty"] != value["unknowns"]:
        raise ValueError("PROPOSAL_UNCERTAINTY_MISMATCH")
    for field in ("initiated_by", "model_version", "generated_at"):
        if proposal[field] != value["provenance"][field]:
            raise ValueError("PROPOSAL_PROVENANCE_MISMATCH")
    if proposal["action_class"] != proposal["risk_context"]["action_id"]:
        raise ValueError("PROPOSAL_ACTION_RISK_BINDING_MISMATCH")
    generated = datetime.fromisoformat(proposal["generated_at"].replace("Z", "+00:00"))
    expires = datetime.fromisoformat(proposal["valid_until"].replace("Z", "+00:00"))
    if expires <= generated:
        raise ValueError("PROPOSAL_VALIDITY_WINDOW_INVALID")
    if proposal["proposal_revision"] != proposal_revision(proposal):
        raise ValueError("PROPOSAL_REVISION_MISMATCH")
    return value


def bind_recommendation(
    draft: RecommendationDraft,
    context: ProposalContext,
    *,
    initiated_by: str,
    model_version: str,
    generated_at: datetime,
    valid_until: datetime,
    repo_root: Path,
) -> dict[str, Any]:
    """Attach trusted identity/context to provider content and validate it."""
    if not isinstance(draft, RecommendationDraft) or not isinstance(
        context, ProposalContext
    ):
        raise ValueError("typed recommendation draft and trusted context are required")
    if draft.recommendation_type != context.action_kind:
        raise ValueError("PROPOSAL_ACTION_CONTEXT_MISMATCH")
    actor = _text(initiated_by, "initiated_by")
    model = _text(model_version, "model_version")
    if generated_at.tzinfo is None or valid_until.tzinfo is None:
        raise ValueError("proposal timestamps must include a timezone")
    generated = generated_at.astimezone(UTC)
    expires = valid_until.astimezone(UTC)
    if expires <= generated:
        raise ValueError("valid_until must be after generated_at")
    generated_text = generated.isoformat().replace("+00:00", "Z")
    expires_text = expires.isoformat().replace("+00:00", "Z")
    recommendation_id = str(uuid4())
    proposal: dict[str, Any] = {
        "proposal_id": str(uuid4()),
        "proposal_revision": "",
        "recommendation_id": recommendation_id,
        "incident_id": draft.incident_id,
        "action_class": context.risk_context.action_id,
        "target": dict(draft.target),
        "intent": draft.intent,
        "expected_benefit": draft.expected_benefit,
        "known_risks": list(draft.known_risks),
        "supporting_evidence_refs": list(context.evidence_refs),
        "counter_evidence_refs": list(draft.counter_evidence_refs),
        "uncertainty": list(draft.unknowns),
        "requires_simulation": draft.requires_simulation,
        "requires_optimization": draft.requires_optimization,
        "suggested_workflow": draft.suggested_workflow,
        "world_id": context.world_id,
        "base_revision": context.base_revision,
        "evidence_refs": list(context.evidence_refs),
        "generated_at": generated_text,
        "valid_until": expires_text,
        "initiated_by": actor,
        "model_version": model,
        "risk_context": context.risk_context.as_dict(),
        "authority_assessment": context.authority_assessment.as_dict(),
        "execution_authority": "PROPOSAL_ONLY",
    }
    proposal["proposal_revision"] = proposal_revision(proposal)
    value: dict[str, Any] = {
        "recommendation_id": recommendation_id,
        "incident_id": draft.incident_id,
        "recommendation_type": draft.recommendation_type,
        "target": dict(draft.target),
        "evidence_refs": list(context.evidence_refs),
        "counter_evidence_refs": list(draft.counter_evidence_refs),
        "expected_benefit": draft.expected_benefit,
        "risks": list(draft.known_risks),
        "unknowns": list(draft.unknowns),
        "confidence_context": draft.confidence_context,
        "requires_simulation": draft.requires_simulation,
        "requires_optimization": draft.requires_optimization,
        "provenance": {
            "producer": "ai-intelligence-service",
            "initiated_by": actor,
            "model_version": model,
            "generated_at": generated_text,
        },
        "world_id": context.world_id,
        "base_revision": context.base_revision,
        "execution_authority": "PROPOSAL_ONLY",
        "action_proposal": proposal,
    }
    validate_recommendation(value, repo_root=repo_root)
    return value


def assess_freshness(
    recommendation: Mapping[str, Any],
    current: ProposalContext,
    *,
    now: datetime,
    repo_root: Path,
    current_proposal_revision: str,
) -> FreshnessAssessment:
    """Fail closed when material state, evidence, policy or proposal content changes."""
    validate_recommendation(recommendation, repo_root=repo_root)
    proposal = recommendation["action_proposal"]
    if recommendation["world_id"] != current.world_id:
        return FreshnessAssessment(FreshnessStatus.STALE, "WORLD_CHANGED")
    if recommendation["base_revision"] != current.base_revision:
        return FreshnessAssessment(FreshnessStatus.STALE, "BASE_REVISION_CHANGED")
    if recommendation["recommendation_type"] != current.action_kind:
        return FreshnessAssessment(FreshnessStatus.STALE, "RISK_CONTEXT_CHANGED")
    if sorted(recommendation["evidence_refs"]) != list(current.evidence_refs):
        return FreshnessAssessment(FreshnessStatus.STALE, "EVIDENCE_SET_CHANGED")
    if proposal["risk_context"] != current.risk_context.as_dict():
        return FreshnessAssessment(FreshnessStatus.STALE, "RISK_CONTEXT_CHANGED")
    if proposal["authority_assessment"] != current.authority_assessment.as_dict():
        return FreshnessAssessment(FreshnessStatus.STALE, "AUTHORITY_CONTEXT_CHANGED")
    if not current_proposal_revision:
        return FreshnessAssessment(
            FreshnessStatus.STALE, "PROPOSAL_REVISION_UNAVAILABLE"
        )
    if current_proposal_revision != proposal["proposal_revision"]:
        return FreshnessAssessment(FreshnessStatus.STALE, "PROPOSAL_REVISION_CHANGED")
    if now.tzinfo is None:
        raise ValueError("freshness time must include a timezone")
    expiry = datetime.fromisoformat(proposal["valid_until"].replace("Z", "+00:00"))
    if now.astimezone(UTC) >= expiry:
        return FreshnessAssessment(FreshnessStatus.EXPIRED, "PROPOSAL_EXPIRED")
    return FreshnessAssessment(FreshnessStatus.CURRENT, "BINDING_CURRENT")
