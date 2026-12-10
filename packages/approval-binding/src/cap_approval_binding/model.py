"""Pure approval binding semantics; no persistence or execution authority."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import TypedDict, cast

_BINDING_FIELDS = (
    "action_proposal_id",
    "proposal_revision",
    "recovery_plan_id",
    "recovery_plan_content_digest",
    "schedule_candidate_id",
    "target",
    "world_id",
    "base_revision",
    "decision_context_version",
    "authority",
)
_AUTHORITY_FIELDS = (
    "risk_class",
    "policy_id",
    "policy_version",
    "action_id",
    "action_version",
    "variant",
    "authority_level",
    "decision",
    "reason_code",
    "hard_human_required",
    "dual_approval_required",
    "required_approver_roles",
    "required_approval_count",
)


class ApprovalAuthorityBindingFields(TypedDict):
    risk_class: str
    policy_id: str
    policy_version: str
    action_id: str
    action_version: int
    variant: str | None
    authority_level: str
    decision: str
    reason_code: str
    hard_human_required: bool
    dual_approval_required: bool
    required_approver_roles: tuple[str, ...]
    required_approval_count: int


class ApprovalRequestBindingFields(TypedDict):
    action_proposal_id: str
    proposal_revision: str
    recovery_plan_id: str | None
    recovery_plan_content_digest: str | None
    schedule_candidate_id: str | None
    target: str
    world_id: str
    base_revision: str
    decision_context_version: str
    authority: ApprovalAuthorityBindingFields


class ApprovalBindingError(ValueError):
    """A binding is malformed or its exact field set is ambiguous."""


class BindingStatus(StrEnum):
    CURRENT = "CURRENT"
    SUPERSEDED = "SUPERSEDED"


def _require_opaque_id(field: str, value: object, *, nullable: bool = False) -> None:
    if nullable and value is None:
        return
    if (
        not isinstance(value, str)
        or not value
        or any(char.isspace() for char in value)
        or value.upper() in {"UNKNOWN", "UNVERIFIABLE", "TBD", "TBD_BY_IMPLEMENTATION"}
    ):
        raise ApprovalBindingError(f"{field} must be a nonblank opaque identifier")


@dataclass(frozen=True, slots=True)
class ApprovalAuthorityBinding:
    """Exact risk and policy outcome that determines approval authority.

    Values come from trusted Action Catalog and AuthorityPolicy evaluation. This
    value object records them; it neither evaluates policy nor authenticates an
    approver. Required approver roles preserve their supplied canonical order.
    """

    risk_class: str
    policy_id: str
    policy_version: str
    action_id: str
    action_version: int
    variant: str | None
    authority_level: str
    decision: str
    reason_code: str
    hard_human_required: bool
    dual_approval_required: bool
    required_approver_roles: tuple[str, ...]
    required_approval_count: int

    def __post_init__(self) -> None:
        for field in (
            "risk_class",
            "policy_id",
            "policy_version",
            "action_id",
            "authority_level",
            "decision",
            "reason_code",
        ):
            _require_opaque_id(field, getattr(self, field))
        _require_opaque_id("variant", self.variant, nullable=True)
        if type(self.action_version) is not int or self.action_version < 1:
            raise ApprovalBindingError("action_version must be a positive integer")
        if self.authority_level not in {"L0", "L1", "L2", "L3", "L4"}:
            raise ApprovalBindingError("authority_level is unsupported")
        if self.decision not in {
            "HUMAN_REQUIRED",
            "DUAL_APPROVAL_REQUIRED",
            "BREAK_GLASS_ONLY",
        }:
            raise ApprovalBindingError("decision does not require an ApprovalRequest")
        if (
            type(self.hard_human_required) is not bool
            or type(self.dual_approval_required) is not bool
        ):
            raise ApprovalBindingError("authority flags must be booleans")
        if not isinstance(self.required_approver_roles, tuple) or not (
            self.required_approver_roles
        ):
            raise ApprovalBindingError(
                "at least one required approver role is required"
            )
        for role in self.required_approver_roles:
            _require_opaque_id("required_approver_role", role)
        if len(set(self.required_approver_roles)) != len(self.required_approver_roles):
            raise ApprovalBindingError("required approver roles must be unique")
        if (
            type(self.required_approval_count) is not int
            or self.required_approval_count < 1
        ):
            raise ApprovalBindingError("required_approval_count must be positive")
        if (self.decision == "DUAL_APPROVAL_REQUIRED") != (self.dual_approval_required):
            raise ApprovalBindingError("dual approval decision and flag must agree")
        if self.dual_approval_required and (
            not self.hard_human_required
            or self.required_approval_count < 2
            or self.required_approval_count != len(self.required_approver_roles)
        ):
            raise ApprovalBindingError(
                "dual approval requires distinct hard-human role slots"
            )

    def to_mapping(self) -> ApprovalAuthorityBindingFields:
        return {
            "risk_class": self.risk_class,
            "policy_id": self.policy_id,
            "policy_version": self.policy_version,
            "action_id": self.action_id,
            "action_version": self.action_version,
            "variant": self.variant,
            "authority_level": self.authority_level,
            "decision": self.decision,
            "reason_code": self.reason_code,
            "hard_human_required": self.hard_human_required,
            "dual_approval_required": self.dual_approval_required,
            "required_approver_roles": self.required_approver_roles,
            "required_approval_count": self.required_approval_count,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> ApprovalAuthorityBinding:
        if set(value) != set(_AUTHORITY_FIELDS):
            raise ApprovalBindingError(
                "authority binding fields are missing or unknown"
            )
        fields = cast(ApprovalAuthorityBindingFields, dict(value))
        return cls(**fields)


@dataclass(frozen=True, slots=True)
class ApprovalRequestBinding:
    """Exact context an ApprovalRequest was created for.

    IDs and revision tokens are opaque and compared without normalization. The
    decision-context version must change whenever material context changes. The
    producer supplies that version; this package does not invent a digest format.
    A missing recovery plan is explicit: both plan fields must be ``None``.
    """

    action_proposal_id: str
    proposal_revision: str
    recovery_plan_id: str | None
    recovery_plan_content_digest: str | None
    schedule_candidate_id: str | None
    target: str
    world_id: str
    base_revision: str
    decision_context_version: str
    authority: ApprovalAuthorityBinding

    def __post_init__(self) -> None:
        for field in (
            "action_proposal_id",
            "proposal_revision",
            "recovery_plan_id",
            "recovery_plan_content_digest",
            "schedule_candidate_id",
            "target",
            "world_id",
            "base_revision",
            "decision_context_version",
        ):
            _require_opaque_id(
                field,
                getattr(self, field),
                nullable=field
                in {
                    "recovery_plan_id",
                    "recovery_plan_content_digest",
                    "schedule_candidate_id",
                },
            )
        if (self.recovery_plan_id is None) != (
            self.recovery_plan_content_digest is None
        ):
            raise ApprovalBindingError(
                "recovery_plan_id and recovery_plan_content_digest must both be set or null"
            )
        if not isinstance(self.authority, ApprovalAuthorityBinding):
            raise ApprovalBindingError("authority must be an ApprovalAuthorityBinding")

    def to_mapping(self) -> ApprovalRequestBindingFields:
        """Return exact binding fields for embedding in an ApprovalRequest."""
        return {
            "action_proposal_id": self.action_proposal_id,
            "proposal_revision": self.proposal_revision,
            "recovery_plan_id": self.recovery_plan_id,
            "recovery_plan_content_digest": self.recovery_plan_content_digest,
            "schedule_candidate_id": self.schedule_candidate_id,
            "target": self.target,
            "world_id": self.world_id,
            "base_revision": self.base_revision,
            "decision_context_version": self.decision_context_version,
            "authority": self.authority.to_mapping(),
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> ApprovalRequestBinding:
        """Decode an exact binding field set; unknown or omitted fields fail closed."""
        if not isinstance(value, Mapping) or set(value) != set(_BINDING_FIELDS):
            raise ApprovalBindingError("binding fields are missing or unknown")
        fields = dict(value)
        authority = fields["authority"]
        if not isinstance(authority, Mapping):
            raise ApprovalBindingError("authority binding must be a mapping")
        return cls(
            action_proposal_id=cast(str, fields["action_proposal_id"]),
            proposal_revision=cast(str, fields["proposal_revision"]),
            recovery_plan_id=cast(str | None, fields["recovery_plan_id"]),
            recovery_plan_content_digest=cast(
                str | None, fields["recovery_plan_content_digest"]
            ),
            schedule_candidate_id=cast(str | None, fields["schedule_candidate_id"]),
            target=cast(str, fields["target"]),
            world_id=cast(str, fields["world_id"]),
            base_revision=cast(str, fields["base_revision"]),
            decision_context_version=cast(str, fields["decision_context_version"]),
            authority=ApprovalAuthorityBinding.from_mapping(authority),
        )


@dataclass(frozen=True, slots=True)
class BindingComparison:
    status: BindingStatus
    mismatched_fields: tuple[str, ...]

    @property
    def is_current(self) -> bool:
        return self.status is BindingStatus.CURRENT

    @property
    def requires_replacement_request(self) -> bool:
        return self.status is BindingStatus.SUPERSEDED


def compare_approval_binding(
    approved: ApprovalRequestBinding, current: ApprovalRequestBinding
) -> BindingComparison:
    """Compare the approved request with trusted current operational context.

    Any changed proposal, plan, target, decision-context, risk or authority value
    supersedes the approval. The caller must persist that lifecycle transition and
    create a new request; this function reports a decision and changes no state.
    """
    if not isinstance(approved, ApprovalRequestBinding) or not isinstance(
        current, ApprovalRequestBinding
    ):
        raise TypeError("approved and current must be ApprovalRequestBinding values")
    comparisons = tuple(
        (field, getattr(approved, field) != getattr(current, field))
        for field in _BINDING_FIELDS
        if field != "authority"
    )
    mismatches = [field for field, changed in comparisons if changed]
    mismatches.extend(
        f"authority.{field}"
        for field in _AUTHORITY_FIELDS
        if getattr(approved.authority, field) != getattr(current.authority, field)
    )
    return BindingComparison(
        status=BindingStatus.SUPERSEDED if mismatches else BindingStatus.CURRENT,
        mismatched_fields=tuple(mismatches),
    )
