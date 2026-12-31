"""Least-privilege PostgreSQL 18 schema migration for Scheduler (CHG-152)."""

from __future__ import annotations

import hashlib
import os
from importlib.resources import files
from typing import Any, LiteralString, cast

import psycopg
from psycopg import Connection, sql
from psycopg.pq import TransactionStatus
from psycopg.rows import DictRow, dict_row

VERSION = "0002_validator_evidence"
_MIGRATIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "0001_scheduler_candidates",
        ("candidate_recovery_plan", "candidate_dispatch_fact"),
    ),
    (
        "0002_validator_evidence",
        ("schedule_validation_evidence",),
    ),
)


def _check_restricted_role(
    connection: Connection[DictRow], role: str, label: str
) -> None:
    if not role.strip():
        raise ValueError(f"explicit {label} role is required")
    row = connection.execute(
        "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolreplication, "
        "rolbypassrls, pg_catalog.pg_has_role(rolname, current_user, 'MEMBER') AS member, "
        "pg_catalog.pg_has_role(current_user, rolname, 'MEMBER') AS reverse_member "
        "FROM pg_catalog.pg_roles WHERE rolname = %s",
        (role,),
    ).fetchone()
    if row is None or any(
        row[field]
        for field in (
            "rolsuper",
            "rolcreatedb",
            "rolcreaterole",
            "rolreplication",
            "rolbypassrls",
            "member",
            "reverse_member",
        )
    ):
        raise ValueError(f"distinct restricted {label} role required: {role!r}")


def migrate(
    connection: Connection[DictRow],
    runtime_role: str,
    *,
    reader_role: str | None = None,
) -> bool:
    """Install the scheduler candidate schema idempotently under caller transaction."""
    if connection.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("an active caller-owned migration transaction is required")
    if connection.info.server_version < 180000:
        raise ValueError("PostgreSQL 18 or newer is required")

    mig_row = connection.execute(
        "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
        "FROM pg_catalog.pg_roles WHERE rolname = current_user"
    ).fetchone()
    if mig_row is None or any(
        mig_row[field]
        for field in (
            "rolsuper",
            "rolcreatedb",
            "rolcreaterole",
            "rolreplication",
            "rolbypassrls",
        )
    ):
        raise ValueError(
            "migration connection must use a restricted non-superuser role"
        )

    _check_restricted_role(connection, runtime_role, "runtime")
    normalized_reader = (
        reader_role.strip() if reader_role and reader_role.strip() else None
    )
    if normalized_reader is not None:
        _check_restricted_role(connection, normalized_reader, "reader")

    connection.execute(
        "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(%s, 0))",
        ("cap-scheduler:migration:0001",),
    )

    existing = connection.execute(
        "SELECT pg_catalog.to_regclass('scheduler.scheduler_schema_migration') AS ledger"
    ).fetchone()
    applied_by_version: dict[str, dict[str, Any]] = {}
    if existing and existing["ledger"]:
        rows = connection.execute(
            "SELECT version, sha256, runtime_role, reader_role "
            "FROM scheduler.scheduler_schema_migration"
        ).fetchall()
        for row in rows:
            applied_by_version[str(row["version"])] = dict(row)

    applied_any = False
    for version, tables in _MIGRATIONS:
        source = (
            files("cap_scheduler_store")
            .joinpath(f"migrations/{version}.sql")
            .read_text("utf-8")
        )
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
        expected = {
            "version": version,
            "sha256": digest,
            "runtime_role": runtime_role,
            "reader_role": normalized_reader,
        }
        if version in applied_by_version:
            if applied_by_version[version] != expected:
                raise ValueError("scheduler migration ledger/checksum mismatch")
            continue

        for stmt in source.split(";\n"):
            if stmt.strip():
                connection.execute(sql.SQL(cast(LiteralString, stmt)))

        connection.execute(
            "INSERT INTO scheduler.scheduler_schema_migration "
            "(version, sha256, runtime_role, reader_role) VALUES (%s, %s, %s, %s)",
            (version, digest, runtime_role, normalized_reader),
        )
        connection.execute("REVOKE ALL ON SCHEMA scheduler FROM PUBLIC")
        connection.execute(
            sql.SQL("GRANT USAGE ON SCHEMA scheduler TO {}").format(
                sql.Identifier(runtime_role)
            )
        )
        for table in tables:
            connection.execute(
                sql.SQL("REVOKE ALL ON TABLE scheduler.{} FROM PUBLIC").format(
                    sql.Identifier(table)
                )
            )
            connection.execute(
                sql.SQL("GRANT SELECT, INSERT ON TABLE scheduler.{} TO {}").format(
                    sql.Identifier(table), sql.Identifier(runtime_role)
                )
            )
            if normalized_reader is not None:
                connection.execute(
                    sql.SQL("GRANT USAGE ON SCHEMA scheduler TO {}").format(
                        sql.Identifier(normalized_reader)
                    )
                )
                connection.execute(
                    sql.SQL("GRANT SELECT ON TABLE scheduler.{} TO {}").format(
                        sql.Identifier(table), sql.Identifier(normalized_reader)
                    )
                )
        applied_any = True
    return applied_any


def migrate_from_env() -> bool:
    """Run scheduler schema migration using CAP_SCHEDULER_MIGRATION_DSN."""
    dsn = os.environ.get("CAP_SCHEDULER_MIGRATION_DSN", "").strip()
    runtime_role = os.environ.get(
        "CAP_SCHEDULER_RUNTIME_ROLE", "cap_scheduler_runtime"
    ).strip()
    reader_role = os.environ.get("CAP_SCHEDULER_READER_ROLE", "").strip() or None
    if not dsn:
        raise RuntimeError("CAP_SCHEDULER_MIGRATION_DSN is required")
    with (
        psycopg.Connection[DictRow].connect(
            dsn, row_factory=dict_row, connect_timeout=10
        ) as conn,
        conn.transaction(),
    ):
        current_user_row = conn.execute("SELECT current_user").fetchone()
        if current_user_row is None:
            raise RuntimeError("unable to resolve PostgreSQL current_user")
        conn.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS scheduler AUTHORIZATION {}").format(
                sql.Identifier(str(current_user_row["current_user"]))
            )
        )
        return migrate(conn, runtime_role, reader_role=reader_role)


def main() -> int:
    migrate_from_env()
    return 0
