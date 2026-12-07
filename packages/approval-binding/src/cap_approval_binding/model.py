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
    "world_id",
    "base_revision",
)


class ApprovalRequestBindingFields(TypedDict):
    action_proposal_id: str
    proposal_revision: str
    recovery_plan_id: str | None
    recovery_plan_content_digest: str | None
    schedule_candidate_id: str | None
    world_id: str
    base_revision: str


class ApprovalBindingError(ValueError):
    """A binding is malformed or its exact field set is ambiguous."""


class BindingStatus(StrEnum):
    CURRENT = "CURRENT"
    SUPERSEDED = "SUPERSEDED"


def _require_opaque_id(field: str, value: object, *, nullable: bool = False) -> None:
    if nullable and value is None:
        return
    if not isinstance(value, str) or not value or any(char.isspace() for char in value):
        raise ApprovalBindingError(f"{field} must be a nonblank opaque identifier")


@dataclass(frozen=True, slots=True)
class ApprovalRequestBinding:
    """Exact context an ApprovalRequest was created for.

    IDs and revision tokens remain opaque and are compared without normalization.
    A missing recovery plan is explicit: both plan fields must be ``None``.
    The plan content digest is used as its immutable content-revision token.
    """

    action_proposal_id: str
    proposal_revision: str
    recovery_plan_id: str | None
    recovery_plan_content_digest: str | None
    schedule_candidate_id: str | None
    world_id: str
    base_revision: str

    def __post_init__(self) -> None:
        _require_opaque_id("action_proposal_id", self.action_proposal_id)
        _require_opaque_id("proposal_revision", self.proposal_revision)
        _require_opaque_id("recovery_plan_id", self.recovery_plan_id, nullable=True)
        _require_opaque_id(
            "recovery_plan_content_digest",
            self.recovery_plan_content_digest,
            nullable=True,
        )
        _require_opaque_id(
            "schedule_candidate_id", self.schedule_candidate_id, nullable=True
        )
        _require_opaque_id("world_id", self.world_id)
        _require_opaque_id("base_revision", self.base_revision)
        if (self.recovery_plan_id is None) != (
            self.recovery_plan_content_digest is None
        ):
            raise ApprovalBindingError(
                "recovery_plan_id and recovery_plan_content_digest must both be set or null"
            )

    def to_mapping(self) -> ApprovalRequestBindingFields:
        """Return the binding fields for embedding in an ApprovalRequest."""
        return {
            "action_proposal_id": self.action_proposal_id,
            "proposal_revision": self.proposal_revision,
            "recovery_plan_id": self.recovery_plan_id,
            "recovery_plan_content_digest": self.recovery_plan_content_digest,
            "schedule_candidate_id": self.schedule_candidate_id,
            "world_id": self.world_id,
            "base_revision": self.base_revision,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> ApprovalRequestBinding:
        """Decode an exact binding field set; unknown or omitted fields fail closed."""
        if not isinstance(value, Mapping):
            raise ApprovalBindingError("binding must be a mapping")
        if set(value) != set(_BINDING_FIELDS):
            raise ApprovalBindingError("binding fields are missing or unknown")
        fields = cast(ApprovalRequestBindingFields, dict(value))
        return cls(**fields)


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
    """Compare the approved request with the current trusted operational context.

    Any changed proposal/plan/candidate identity, world, or base operational
    revision supersedes the approval context. The caller must create a new
    request; this function reports a decision and never changes persisted state.
    """
    if not isinstance(approved, ApprovalRequestBinding) or not isinstance(
        current, ApprovalRequestBinding
    ):
        raise TypeError("approved and current must be ApprovalRequestBinding values")
    comparisons = (
        (
            "action_proposal_id",
            approved.action_proposal_id != current.action_proposal_id,
        ),
        ("proposal_revision", approved.proposal_revision != current.proposal_revision),
        ("recovery_plan_id", approved.recovery_plan_id != current.recovery_plan_id),
        (
            "recovery_plan_content_digest",
            approved.recovery_plan_content_digest
            != current.recovery_plan_content_digest,
        ),
        (
            "schedule_candidate_id",
            approved.schedule_candidate_id != current.schedule_candidate_id,
        ),
        ("world_id", approved.world_id != current.world_id),
        ("base_revision", approved.base_revision != current.base_revision),
    )
    mismatches = tuple(field for field, changed in comparisons if changed)
    return BindingComparison(
        status=BindingStatus.SUPERSEDED if mismatches else BindingStatus.CURRENT,
        mismatched_fields=mismatches,
    )
