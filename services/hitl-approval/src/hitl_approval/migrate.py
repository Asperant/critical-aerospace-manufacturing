"""One-shot database migration command, separate from the runtime identity."""

from __future__ import annotations

import os
from importlib.resources import files

import psycopg


def migrate(database_url: str) -> tuple[str, ...]:
    """Apply the ordered, idempotent HITL schema migrations explicitly."""
    if not database_url.strip():
        raise ValueError("migration database URL is required")
    root = files("cap_approval_audit").joinpath("migrations")
    migrations = tuple(sorted(item for item in root.iterdir() if item.name.endswith(".sql")))
    if not migrations:
        raise RuntimeError("no HITL schema migrations are packaged")
    applied: list[str] = []
    with psycopg.connect(database_url) as connection:
        for migration in migrations:
            connection.execute(migration.read_text(encoding="utf-8"))
            applied.append(migration.name)
    return tuple(applied)


def main() -> None:
    """Apply schemas only when an operator supplies the dedicated migration DSN."""
    database_url = os.environ.get("CAP_HITL_MIGRATION_DATABASE_URL", "")
    for name in migrate(database_url):
        print(f"Applied idempotent HITL schema: {name}")
