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

__all__ = [
    "ActionOutcome",
    "ActorContext",
    "ActorType",
    "AppendResult",
    "ApprovalDecision",
    "ApprovalRecord",
    "ApprovalRecordConflict",
    "ApprovalRecordError",
    "PostgresApprovalRecordStore",
    "RevisionBindingSnapshot",
    "SubjectReference",
]
