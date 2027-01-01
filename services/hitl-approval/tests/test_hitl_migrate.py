"""WP-AUTO-006 HITL migration tests for the audit reader grant."""

from __future__ import annotations

from types import SimpleNamespace

import psycopg
import pytest
from hitl_approval.migrate import main as hitl_migrate
from psycopg import sql
from psycopg.pq import TransactionStatus

READER = "cap_automation_approval_audit_reader"
RUNTIME = "cap_hitl_runtime"
DSN = "postgresql://cap_hitl_migrator@fixture/cap"


class MigrationConnection:
    info = SimpleNamespace(transaction_status=TransactionStatus.INTRANS)

    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(
        self, statement: str | sql.Composable, params: object = None
    ) -> MigrationConnection:
        self.statements.append(
            statement.as_string(None)
            if isinstance(statement, sql.Composable)
            else statement
        )
        return self

    def fetchone(self) -> tuple[object, ...]:
        return ("restricted", False, False, False, False, False)

    def __enter__(self) -> MigrationConnection:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def test_hitl_migration_creates_audit_then_grants_select_to_the_reader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = MigrationConnection()
    logins: list[str] = []

    def connect(dsn: str) -> MigrationConnection:
        logins.append(dsn)
        return connection

    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setenv("CAP_HITL_MIGRATION_DATABASE_URL", DSN)
    monkeypatch.setenv("CAP_HITL_RUNTIME_ROLE", RUNTIME)
    monkeypatch.setenv("CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE", READER)

    hitl_migrate()

    statements = connection.statements
    assert logins == [DSN]
    reader_grants = [
        s for s in statements if s.startswith("GRANT") and f'"{READER}"' in s
    ]
    assert reader_grants == [
        f'GRANT USAGE ON SCHEMA audit TO "{READER}"',
        f'GRANT SELECT ON TABLE audit."approval_records" TO "{READER}"',
        f'GRANT SELECT ON TABLE audit."approval_consumptions" TO "{READER}"',
        f'GRANT SELECT ON TABLE audit."approval_requests" TO "{READER}"',
    ]
    created = next(
        i for i, s in enumerate(statements) if "CREATE SCHEMA IF NOT EXISTS audit" in s
    )
    assert created < statements.index(reader_grants[0])


def test_hitl_migration_rejects_the_runtime_role_as_reader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def connect(*_: object) -> None:
        pytest.fail("connected before the roles were validated")

    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setenv("CAP_HITL_MIGRATION_DATABASE_URL", DSN)
    monkeypatch.setenv("CAP_HITL_RUNTIME_ROLE", RUNTIME)
    monkeypatch.setenv("CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE", RUNTIME)

    with pytest.raises(ValueError, match="must differ"):
        hitl_migrate()
