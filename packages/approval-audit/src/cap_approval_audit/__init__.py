"""Approval records and protected-action audit persistence."""

from cap_approval_audit.application import (
    ApprovalApplicationError,
    CreateApprovalRequest,
    SubmitApprovalDecision,
    build_decision_record,
    create_approval_snapshot,
)
from cap_approval_audit.break_glass import (
    BreakGlassError,
    BreakGlassGrant,
    BreakGlassReason,
    BreakGlassReview,
    BreakGlassUse,
    BreakGlassUsedRecord,
    PostgresBreakGlassStore,
)
from cap_approval_audit.postgres import (
    ApprovalConnection,
    approval_connection,
    check_approval_database,
    migrate_approval_database,
)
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
from cap_approval_audit.requests import (
    ApprovalRequestSnapshot,
    PostgresApprovalRequestStore,
    RequestConflict,
    RequestInsertResult,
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
    "BreakGlassError",
    "BreakGlassGrant",
    "BreakGlassReason",
    "BreakGlassReview",
    "BreakGlassUse",
    "BreakGlassUsedRecord",
    "PostgresBreakGlassStore",
    "ActionOutcome",
    "ApprovalApplicationError",
    "ActorContext",
    "ActorType",
    "ApprovalConsumptionConflict",
    "ApprovalConsumptionReceipt",
    "ApprovalConnection",
    "AppendResult",
    "ApprovalDecision",
    "ApprovalRecord",
    "ApprovalRecordConflict",
    "ApprovalRecordError",
    "ApprovalRequestSnapshot",
    "CreateApprovalRequest",
    "ApprovalVerificationError",
    "ApprovalVerificationRequest",
    "PostgresApprovalVerifier",
    "PostgresApprovalRecordStore",
    "PostgresApprovalRequestStore",
    "RequestConflict",
    "RequestInsertResult",
    "RevisionBindingSnapshot",
    "SubjectReference",
    "SubmitApprovalDecision",
    "VerifiedApproval",
    "build_decision_record",
    "approval_connection",
    "check_approval_database",
    "create_approval_snapshot",
    "migrate_approval_database",
]
