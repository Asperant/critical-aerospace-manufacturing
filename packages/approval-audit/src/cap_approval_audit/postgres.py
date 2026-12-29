"""PostgreSQL adapter for the approval-audit package's durable records."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from importlib.resources import files
from typing import Any, Protocol

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus

AUDIT_READ_TABLES = (
    "approval_records",
    "approval_consumptions",
    "approval_requests",
)
AUDIT_RUNTIME_TABLES = (
    *AUDIT_READ_TABLES,
    "approval_decision_idempotency",
)


class ApprovalCursor(Protocol):
    async def fetchone(self) -> Sequence[object] | None: ...


class ApprovalTransaction(Protocol):
    async def __aenter__(self) -> object: ...
    async def __aexit__(
        self, exc_type: object, exc: object, traceback: object
    ) -> bool | None: ...


class ApprovalConnection(Protocol):
    def transaction(self) -> ApprovalTransaction: ...
    async def execute(
        self, query: str, params: Sequence[object] = ()
    ) -> ApprovalCursor: ...


@asynccontextmanager
async def approval_connection(database_url: str) -> AsyncIterator[ApprovalConnection]:
    """Open one domain-owned connection without exposing a driver to services."""
    if not database_url.strip():
        raise ValueError("approval database URL is required")
    async with await psycopg.AsyncConnection.connect(database_url) as connection:
        yield connection


async def check_approval_database(database_url: str) -> None:
    async with approval_connection(database_url) as connection:
        await connection.execute("SELECT 1")


def grant_approval_audit_reader(
    connection: psycopg.Connection[Any],
    reader_role: str,
) -> None:
    """Grant least-privilege SELECT-only audit lookup to an existing restricted role."""
    role = reader_role.strip()
    if not role:
        raise ValueError("explicit non-empty reader role is required")
    if connection.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("an active caller transaction is required")
    row = connection.execute(
        "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, "
        "rolreplication, rolbypassrls "
        "FROM pg_catalog.pg_roles WHERE rolname = %s",
        (role,),
    ).fetchone()
    if row is None or any(row[1:]):
        raise ValueError(
            f"distinct restricted non-superuser reader role required: {role!r}"
        )
    connection.execute(
        sql.SQL("GRANT USAGE ON SCHEMA audit TO {}").format(sql.Identifier(role))
    )
    for table in AUDIT_READ_TABLES:
        connection.execute(
            sql.SQL("GRANT SELECT ON TABLE audit.{} TO {}").format(
                sql.Identifier(table), sql.Identifier(role)
            )
        )


def grant_approval_audit_runtime(
    connection: psycopg.Connection[Any], role: str
) -> None:
    """Grant only least-privilege append/read privileges on audit.* to the runtime role."""
    if not role or not role.strip():
        raise ValueError("explicit non-empty runtime role is required")
    if connection.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("an active caller transaction is required")
    row = connection.execute(
        "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, "
        "rolreplication, rolbypassrls "
        "FROM pg_catalog.pg_roles WHERE rolname = %s",
        (role,),
    ).fetchone()
    if row is None or any(row[1:]):
        raise ValueError(
            f"distinct restricted non-superuser runtime role required: {role!r}"
        )
    connection.execute(
        sql.SQL("GRANT USAGE ON SCHEMA audit TO {}").format(sql.Identifier(role))
    )
    for table in AUDIT_RUNTIME_TABLES:
        connection.execute(
            sql.SQL("GRANT SELECT, INSERT ON TABLE audit.{} TO {}").format(
                sql.Identifier(table), sql.Identifier(role)
            )
        )


def migrate_approval_database(
    database_url: str,
    *,
    reader_roles: Sequence[str] = (),
    runtime_roles: Sequence[str] = (),
) -> tuple[str, ...]:
    """Apply packaged, idempotent schema migrations using the migration identity."""
    if not database_url.strip():
        raise ValueError("approval migration database URL is required")
    root = files("cap_approval_audit").joinpath("migrations")
    migrations = tuple(
        sorted(item for item in root.iterdir() if item.name.endswith(".sql"))
    )
    if not migrations:
        raise RuntimeError("no HITL schema migrations are packaged")
    applied: list[str] = []
    with psycopg.connect(database_url) as connection:
        for migration in migrations:
            connection.execute(migration.read_text(encoding="utf-8"))
            applied.append(migration.name)
        for reader_role in reader_roles:
            grant_approval_audit_reader(connection, reader_role)
        for runtime_role in runtime_roles:
            grant_approval_audit_runtime(connection, runtime_role)
    return tuple(applied)
