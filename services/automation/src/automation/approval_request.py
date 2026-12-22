"""Immutable schedule-activation approval bindings (WP-HITL-002, CHG-102).

The types here describe an ApprovalRequest and its exact decision context. They do
not persist requests, authenticate an HTTP caller, or grant activation authority;
those remain Automation workflow and authenticated Approval Center responsibilities.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime
from typing import Literal

from automation.model import digest, ident, utc

APPROVAL_CONTRACT = "automation.schedule-activation-approval-request.v1"
APPROVER_ROLE = "MANUFACTURING_OPERATIONS"


@dataclass(frozen=True)
class ScheduleApprovalBindingV1:
    proposal_id: str
    proposal_revision: str
    schedule_id: str
    schedule_revision: str
    world_id: str
    world_kind: Literal["PRIMARY"]
    run_id: str
    branch_id: str
    source_revision: str
    source_digest: str
    validator_evidence_id: str
    validator_evidence_digest: str
    policy_revision: str

    def well_formed(self) -> bool:
        return (
            all(
                ident(value)
                for value in (
                    self.proposal_id,
                    self.proposal_revision,
                    self.schedule_id,
                    self.schedule_revision,
                    self.world_id,
                    self.run_id,
                    self.branch_id,
                    self.source_revision,
                    self.validator_evidence_id,
                    self.policy_revision,
                )
            )
            and self.world_kind == "PRIMARY"
            and digest(self.source_digest)
            and digest(self.validator_evidence_digest)
        )


@dataclass(frozen=True)
class ScheduleApprovalRequestV1:
    contract_version: Literal["automation.schedule-activation-approval-request.v1"]
    request_id: str
    workflow_id: str
    action_class: Literal["ActivateSchedule"]
    requested_by: str
    requested_at: datetime
    expires_at: datetime
    required_approver_role: Literal["MANUFACTURING_OPERATIONS"]
    required_approval_count: Literal[1]
    binding: ScheduleApprovalBindingV1
    status: Literal[
        "PENDING",
        "APPROVED",
        "REJECTED",
        "EXPIRED",
        "CANCELLED",
        "SUPERSEDED",
        "REVOKED",
        "CONSUMED",
    ] = "PENDING"
    superseded_at: datetime | None = None
    superseded_reason: str | None = None

    def well_formed(self) -> bool:
        return (
            self.contract_version == APPROVAL_CONTRACT
            and ident(self.request_id)
            and ident(self.workflow_id)
            and self.action_class == "ActivateSchedule"
            and ident(self.requested_by)
            and utc(self.requested_at)
            and utc(self.expires_at)
            and self.requested_at < self.expires_at
            and self.required_approver_role == APPROVER_ROLE
            and self.required_approval_count == 1
            and isinstance(self.binding, ScheduleApprovalBindingV1)
            and self.binding.well_formed()
            and self.status
            in {
                "PENDING",
                "APPROVED",
                "REJECTED",
                "EXPIRED",
                "CANCELLED",
                "SUPERSEDED",
                "REVOKED",
                "CONSUMED",
            }
            and (
                self.status == "SUPERSEDED"
                and utc(self.superseded_at)
                and ident(self.superseded_reason)
                or self.status != "SUPERSEDED"
                and self.superseded_at is None
                and self.superseded_reason is None
            )
        )

    def to_wire(self) -> dict[str, object]:
        """Return the strict versioned request shape with UTC ISO instants."""
        if not self.well_formed():
            raise ValueError("schedule approval request is malformed")

        def instant(value: datetime | None) -> str | None:
            return (
                None
                if value is None
                else value.astimezone(UTC)
                .isoformat(timespec="microseconds")
                .replace("+00:00", "Z")
            )

        return {
            "contract_version": self.contract_version,
            "request_id": self.request_id,
            "workflow_id": self.workflow_id,
            "action_class": self.action_class,
            "requested_by": self.requested_by,
            "requested_at": instant(self.requested_at),
            "expires_at": instant(self.expires_at),
            "required_approver_role": self.required_approver_role,
            "required_approval_count": self.required_approval_count,
            "status": self.status,
            "superseded_at": instant(self.superseded_at),
            "superseded_reason": self.superseded_reason,
            "binding": {
                field.name: getattr(self.binding, field.name)
                for field in fields(self.binding)
            },
        }


@dataclass(frozen=True)
class ScheduleApprovalDecisionV1:
    request_id: str
    decision: Literal["APPROVE", "REJECT"]
    approver_id: str
    authenticated: bool
    human: bool
    roles: frozenset[str]
    decided_at: datetime
    binding: ScheduleApprovalBindingV1


@dataclass(frozen=True)
class ApprovalEvaluation:
    accepted: bool
    reason: str | None = None


def evaluate_schedule_approval(
    request: ScheduleApprovalRequestV1,
    decision: ScheduleApprovalDecisionV1,
    *,
    current_binding: ScheduleApprovalBindingV1,
    now: datetime,
) -> ApprovalEvaluation:
    """Validate a human decision against trusted principal and current exact facts."""
    if not utc(now) or not request.well_formed():
        return ApprovalEvaluation(False, "REQUEST_OR_CLOCK_INVALID")
    if request.status != "PENDING":
        return ApprovalEvaluation(False, "REQUEST_NOT_PENDING")
    if now >= request.expires_at:
        return ApprovalEvaluation(False, "REQUEST_EXPIRED")
    if not current_binding.well_formed() or current_binding != request.binding:
        return ApprovalEvaluation(False, "REQUEST_SUPERSEDED")
    if (
        not isinstance(decision, ScheduleApprovalDecisionV1)
        or decision.request_id != request.request_id
        or decision.binding != request.binding
    ):
        return ApprovalEvaluation(False, "DECISION_BINDING_MISMATCH")
    if (
        not decision.authenticated
        or not decision.human
        or APPROVER_ROLE not in decision.roles
        or not ident(decision.approver_id)
    ):
        return ApprovalEvaluation(False, "APPROVER_AUTHORITY_INVALID")
    if decision.approver_id == request.requested_by:
        return ApprovalEvaluation(False, "SELF_APPROVAL")
    if not utc(decision.decided_at) or decision.decided_at > now:
        return ApprovalEvaluation(False, "DECISION_TIME_INVALID")
    if decision.decision != "APPROVE":
        return ApprovalEvaluation(False, "DECISION_NOT_APPROVED")
    return ApprovalEvaluation(True)


def supersede_schedule_approval_request(
    request: ScheduleApprovalRequestV1,
    *,
    current_binding: ScheduleApprovalBindingV1,
    at: datetime,
) -> ScheduleApprovalRequestV1:
    """Return an immutable superseded copy when a material binding changed."""
    if not request.well_formed() or request.status != "PENDING":
        raise ValueError("only a well-formed pending request can be superseded")
    if not utc(at):
        raise ValueError("superseded_at must be UTC")
    if current_binding == request.binding:
        return request
    changed = tuple(
        name
        for name in (field.name for field in fields(request.binding))
        if getattr(request.binding, name) != getattr(current_binding, name)
    )
    return replace(
        request,
        status="SUPERSEDED",
        superseded_at=at.astimezone(UTC),
        superseded_reason="MATERIAL_BINDING_CHANGED:" + ",".join(changed),
    )
