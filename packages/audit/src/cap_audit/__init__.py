"""Protected-action audit store, separated from observability telemetry (WP-OBS-004)."""

from cap_audit.record import (
    CATEGORIES,
    SCHEMA_ID,
    AuditRecordError,
    canonical_bytes,
    digest,
    problems,
    validate,
)
from cap_audit.store import (
    AuditReceipt,
    AuditStore,
    AuditStoreError,
    AuditUnavailable,
    DuplicateRecordError,
    StoredRecord,
    migrate,
)

__version__ = "0.1.0"
__all__ = [
    "CATEGORIES",
    "SCHEMA_ID",
    "AuditReceipt",
    "AuditRecordError",
    "AuditStore",
    "AuditStoreError",
    "AuditUnavailable",
    "DuplicateRecordError",
    "StoredRecord",
    "canonical_bytes",
    "digest",
    "migrate",
    "problems",
    "validate",
]
