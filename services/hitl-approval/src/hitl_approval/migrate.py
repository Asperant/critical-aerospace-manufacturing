"""One-shot database migration command, separate from the runtime identity."""

from __future__ import annotations

import os

from cap_approval_audit import migrate_approval_database


def migrate(database_url: str) -> tuple[str, ...]:
    """Apply the ordered, idempotent HITL schema migrations explicitly."""
    return migrate_approval_database(database_url)


def main() -> None:
    """Apply schemas only when an operator supplies the dedicated migration DSN."""
    database_url = os.environ.get("CAP_HITL_MIGRATION_DATABASE_URL", "")
    for name in migrate(database_url):
        print(f"Applied idempotent HITL schema: {name}")
