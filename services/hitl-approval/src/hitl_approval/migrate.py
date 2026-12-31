"""One-shot database migration command, separate from the runtime identity."""

from __future__ import annotations

import os

from cap_approval_audit import migrate_approval_database


def migrate(
    database_url: str, *, runtime_role: str = "", audit_reader_role: str = ""
) -> tuple[str, ...]:
    """Apply the ordered, idempotent HITL schema migrations explicitly.

    The schema owner also applies the CHG-154 SELECT-only reader grant.
    """
    role = runtime_role.strip()
    reader = audit_reader_role.strip()
    if reader and reader == role:
        raise ValueError("the audit reader role must differ from the runtime role")
    return migrate_approval_database(
        database_url,
        reader_roles=(reader,) if reader else (),
        runtime_roles=(role,) if role else (),
    )


def main() -> None:
    """Apply schemas only when an operator supplies the dedicated migration DSN."""
    database_url = os.environ.get("CAP_HITL_MIGRATION_DATABASE_URL", "")
    runtime_role = os.environ.get("CAP_HITL_RUNTIME_ROLE", "")
    audit_reader_role = os.environ.get("CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE", "")
    for name in migrate(
        database_url,
        runtime_role=runtime_role,
        audit_reader_role=audit_reader_role,
    ):
        print(f"Applied idempotent HITL schema: {name}")
