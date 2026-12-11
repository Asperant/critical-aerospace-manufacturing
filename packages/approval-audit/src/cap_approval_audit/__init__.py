"""Approval records and protected-action audit persistence."""

from cap_approval_audit.records import (
    ActionOutcome,
    ActorContext,
    ActorType,
    ApprovalDecision,
    ApprovalRecord,
    ApprovalRecordError,
    RevisionBindingSnapshot,
    SubjectReference,
)
from cap_approval_audit.store import (
    AppendResult,
    ApprovalRecordConflict,
    PostgresApprovalRecordStore,
)
from cap_approval_audit.verification import (
    ApprovalConsumptionConflict,
    ApprovalConsumptionReceipt,
    ApprovalVerificationError,
    ApprovalVerificationRequest,
    PostgresApprovalVerifier,
    VerifiedApproval,
)

__all__ = [
    "ActionOutcome",
    "ActorContext",
    "ActorType",
    "ApprovalConsumptionConflict",
    "ApprovalConsumptionReceipt",
    "AppendResult",
    "ApprovalDecision",
    "ApprovalRecord",
    "ApprovalRecordConflict",
    "ApprovalRecordError",
    "ApprovalVerificationError",
    "ApprovalVerificationRequest",
    "PostgresApprovalVerifier",
    "PostgresApprovalRecordStore",
    "RevisionBindingSnapshot",
    "SubjectReference",
    "VerifiedApproval",
]
