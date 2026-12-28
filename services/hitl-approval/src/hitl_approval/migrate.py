"""One-shot database migration command, separate from the runtime identity."""

from __future__ import annotations

import os

import psycopg
from cap_approval_audit import migrate_approval_database
from psycopg import sql


def migrate(database_url: str, *, runtime_role: str = "") -> tuple[str, ...]:
    """Apply the ordered, idempotent HITL schema migrations explicitly."""
    applied = migrate_approval_database(database_url)
    role = runtime_role.strip()
    if role:
        with psycopg.connect(database_url) as conn:
            row = conn.execute(
                "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
                "FROM pg_catalog.pg_roles WHERE rolname = %s",
                (role,),
            ).fetchone()
            if row is None or any(row):
                raise ValueError(f"least-privilege runtime role required: {role!r}")
            conn.execute(
                sql.SQL("GRANT USAGE ON SCHEMA audit TO {}").format(
                    sql.Identifier(role)
                )
            )
            for table in (
                "approval_records",
                "approval_consumptions",
                "approval_requests",
                "approval_decision_idempotency",
                "break_glass_grants",
                "break_glass_uses",
                "break_glass_reviews",
            ):
                conn.execute(
                    sql.SQL("GRANT SELECT, INSERT ON TABLE audit.{} TO {}").format(
                        sql.Identifier(table), sql.Identifier(role)
                    )
                )
    return applied


def main() -> None:
    """Apply schemas only when an operator supplies the dedicated migration DSN."""
    database_url = os.environ.get("CAP_HITL_MIGRATION_DATABASE_URL", "")
    runtime_role = os.environ.get("CAP_HITL_RUNTIME_ROLE", "")
    for name in migrate(database_url, runtime_role=runtime_role):
        print(f"Applied idempotent HITL schema: {name}")
