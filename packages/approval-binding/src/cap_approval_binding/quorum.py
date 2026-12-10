"""Pure dual-approval quorum validation over persisted approval records."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from cap_approval_binding.model import ApprovalRequestBinding

_SHA256 = re.compile(r"[0-9a-f]{64}")


class ApprovalQuorumStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    INVALID = "INVALID"


class _ApprovalActor(Protocol):
    principal_id: str
    actor_type: str
    role: str


class _RevisionBinding(Protocol):
    sha256: str


class ApprovalRecordView(Protocol):
    """Read-only fields consumed from the durable ApprovalRecord model."""

    approval_request_id: str
    decision: str
    actor: _ApprovalActor
    revision_binding: _RevisionBinding


@dataclass(frozen=True, slots=True)
class ApprovalQuorumResult:
    status: ApprovalQuorumStatus
    required_approval_count: int
    approved_count: int
    satisfied_roles: tuple[str, ...]
    missing_roles: tuple[str, ...]
    reason_codes: tuple[str, ...]


def evaluate_dual_approval_quorum(
    *,
    binding: ApprovalRequestBinding,
    approval_request_id: str,
    requester_principal_id: str,
    request_binding_sha256: str,
    records: Sequence[ApprovalRecordView],
) -> ApprovalQuorumResult:
    """Require a complete dual quorum of distinct, authorized human principals.

    The records must come from the trusted durable approval store. The caller
    supplies the immutable request binding digest and the authenticated
    requester's principal ID. Sessions and display names are never identity keys.
    This function performs no authentication, persistence, locking, expiry check,
    or execution authorization.
    """
    authority = binding.authority
    required_count = authority.required_approval_count
    required_roles = authority.required_approver_roles
    invalid: set[str] = set()

    if (
        not authority.dual_approval_required
        or authority.decision != "DUAL_APPROVAL_REQUIRED"
    ):
        invalid.add("DUAL_APPROVAL_NOT_REQUIRED")
    if required_count < 2 or len(required_roles) != required_count:
        invalid.add("DUAL_POLICY_INVALID")
    if (
        not approval_request_id
        or approval_request_id != approval_request_id.strip()
        or not requester_principal_id
        or requester_principal_id != requester_principal_id.strip()
        or not _SHA256.fullmatch(request_binding_sha256)
    ):
        invalid.add("REQUEST_CONTEXT_INVALID")

    seen_principals: set[str] = set()
    satisfied_roles: set[str] = set()
    approved_count = 0
    for record in records:
        if record.approval_request_id != approval_request_id:
            invalid.add("APPROVAL_REQUEST_MISMATCH")
            continue
        if record.revision_binding.sha256 != request_binding_sha256:
            invalid.add("APPROVAL_BINDING_MISMATCH")
            continue
        if record.decision != "APPROVED":
            invalid.add("APPROVAL_NOT_APPROVED")
            continue
        actor = record.actor
        principal_id = actor.principal_id
        if actor.actor_type != "HUMAN":
            invalid.add("HUMAN_APPROVER_REQUIRED")
            continue
        if (
            not principal_id
            or principal_id != principal_id.strip()
            or not actor.role
            or actor.role != actor.role.strip()
        ):
            invalid.add("APPROVER_IDENTITY_INVALID")
            continue
        if principal_id == requester_principal_id:
            invalid.add("SELF_APPROVAL_FORBIDDEN")
            continue
        if principal_id in seen_principals:
            invalid.add("DUPLICATE_APPROVER_IDENTITY")
            continue
        seen_principals.add(principal_id)
        if actor.role not in required_roles:
            invalid.add("APPROVER_ROLE_UNAUTHORIZED")
            continue
        approved_count += 1
        satisfied_roles.add(actor.role)

    missing_roles = tuple(
        role for role in required_roles if role not in satisfied_roles
    )
    if invalid:
        return ApprovalQuorumResult(
            status=ApprovalQuorumStatus.INVALID,
            required_approval_count=required_count,
            approved_count=approved_count,
            satisfied_roles=tuple(
                role for role in required_roles if role in satisfied_roles
            ),
            missing_roles=missing_roles,
            reason_codes=tuple(sorted(invalid)),
        )
    if approved_count < required_count or missing_roles:
        return ApprovalQuorumResult(
            status=ApprovalQuorumStatus.PENDING,
            required_approval_count=required_count,
            approved_count=approved_count,
            satisfied_roles=tuple(
                role for role in required_roles if role in satisfied_roles
            ),
            missing_roles=missing_roles,
            reason_codes=("APPROVAL_QUORUM_PENDING",),
        )
    return ApprovalQuorumResult(
        status=ApprovalQuorumStatus.APPROVED,
        required_approval_count=required_count,
        approved_count=approved_count,
        satisfied_roles=tuple(
            role for role in required_roles if role in satisfied_roles
        ),
        missing_roles=(),
        reason_codes=(),
    )
