from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
from typing import cast

import psycopg
import pytest
from cap_demo_runtime.migrate import (
    _retry_database_startup,
    _run_once,
    _simulator_sql,
    migrate_automation_state,
    migrate_simulator_state,
)
from psycopg import sql
from psycopg.pq import TransactionStatus
from psycopg.rows import DictRow


def test_migration_retries_transient_postgres_startup_and_then_succeeds() -> None:
    calls = 0
    delays: list[float] = []

    def operation() -> None:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise psycopg.OperationalError("database system is starting up")

    _retry_database_startup(operation, attempts=3, sleep=delays.append)

    assert calls == 3
    assert delays == [1.0, 2.0]


def test_migration_fails_closed_after_bounded_retries() -> None:
    calls = 0

    def operation() -> None:
        nonlocal calls
        calls += 1
        raise psycopg.OperationalError("connection refused")

    with pytest.raises(RuntimeError, match="after 2 attempts"):
        _retry_database_startup(operation, attempts=2, sleep=lambda _: None)
    assert calls == 2


def test_simulator_migration_limits_snapshot_and_core_table_grants() -> None:
    class Connection:
        def __init__(self) -> None:
            self.statements: list[str] = []

        def execute(self, statement: str | sql.Composable) -> None:
            rendered = (
                statement.as_string(None)
                if isinstance(statement, sql.Composable)
                else statement
            )
            self.statements.append(rendered)

    connection = Connection()
    migrate_simulator_state(
        cast(psycopg.Connection[DictRow], connection),
        _simulator_sql(),
        "cap_simulator_runtime",
        "cap_core_runtime",
        "cap_twin_runtime",
    )

    assert (
        "GRANT SELECT, INSERT ON TABLE simulator.physical_state_snapshot "
        'TO "cap_simulator_runtime"'
    ) in connection.statements
    assert (
        "GRANT SELECT ON TABLE simulator.physical_state_snapshot "
        'TO "cap_core_runtime"'
    ) in connection.statements
    assert (
        "GRANT SELECT ON TABLE simulator.physical_state_snapshot "
        'TO "cap_twin_runtime"'
    ) in connection.statements
    assert (
        'GRANT USAGE ON SCHEMA simulator TO "cap_twin_runtime"' in connection.statements
    )
    assert (
        'GRANT USAGE ON SCHEMA core TO "cap_simulator_runtime"' in connection.statements
    )
    assert all(
        f'GRANT SELECT ON TABLE core."{table}" TO "cap_simulator_runtime"'
        in connection.statements
        for table in (
            "lot",
            "production_order",
            "material_hold",
            "manufacturing_route",
            "route_visit",
            "equipment",
            "serialized_component",
        )
    )
    assert not any(
        "UPDATE ON TABLE simulator.physical_state_snapshot" in s
        for s in connection.statements
    )
    assert not any(
        "DELETE ON TABLE simulator.physical_state_snapshot" in s
        for s in connection.statements
    )


def test_automation_migration_creates_private_schema_before_delegating(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Connection:
        def __init__(self) -> None:
            self.statements: list[str] = []

        def execute(self, statement: str | sql.Composable) -> None:
            rendered = (
                statement.as_string(None)
                if isinstance(statement, sql.Composable)
                else statement
            )
            self.statements.append(rendered)

    delegated: list[tuple[str, str | None]] = []

    def _fake_migrate_automation(
        _connection: object, writer_role: str, *, reader_role: str | None = None
    ) -> bool:
        delegated.append((writer_role, reader_role))
        return True

    monkeypatch.setattr(
        "cap_demo_runtime.migrate.migrate_automation", _fake_migrate_automation
    )
    connection = Connection()
    migrate_automation_state(
        cast(psycopg.Connection[DictRow], connection),
        "cap_migrator",
        "cap_automation_runtime",
        reader_role="cap_automation_history_reader",
    )

    assert connection.statements == [
        'CREATE SCHEMA IF NOT EXISTS "automation" AUTHORIZATION "cap_migrator"',
        "REVOKE ALL ON SCHEMA automation FROM PUBLIC",
    ]
    assert delegated == [("cap_automation_runtime", "cap_automation_history_reader")]


def _set_run_once_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAP_PG_ADMIN_DSN", "postgresql://fixture")
    monkeypatch.setenv("CAP_MIGRATION_USER", "cap_migrator")
    for name in (
        "CAP_MIGRATION_ROLE",
        "CAP_CORE_RUNTIME_ROLE",
        "CAP_TWIN_RUNTIME_ROLE",
        "CAP_SIMULATOR_RUNTIME_ROLE",
        "CAP_AUTOMATION_RUNTIME_ROLE",
        "CAP_AUTOMATION_HISTORY_READER_ROLE",
        "CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE",
    ):
        monkeypatch.delenv(name, raising=False)
    for prefix in (
        "MIGRATION",
        "CORE_RUNTIME",
        "TWIN_RUNTIME",
        "SIMULATOR_RUNTIME",
        "AUTOMATION_RUNTIME",
        "AUTOMATION_HISTORY_READER",
        "AUTOMATION_APPROVAL_AUDIT_READER",
    ):
        monkeypatch.setenv(f"CAP_{prefix}_PASSWORD", "fixture")


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"CAP_AUTOMATION_HISTORY_READER_ROLE": ""}, "are required"),
        ({"CAP_AUTOMATION_HISTORY_READER_ROLE": "  "}, "are required"),
        ({"CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE": ""}, "are required"),
        ({"CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE": "  "}, "are required"),
        (
            {
                "CAP_AUTOMATION_HISTORY_READER_ROLE": "cap_shared_reader",
                "CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE": "cap_shared_reader",
            },
            "must be different",
        ),
        (
            {
                "CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE": (
                    "cap_automation_history_reader"
                )
            },
            "must be different",
        ),
        (
            {
                "CAP_AUTOMATION_HISTORY_READER_ROLE": (
                    "cap_automation_approval_audit_reader"
                )
            },
            "must be different",
        ),
        (
            {"CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE": "cap_automation_runtime"},
            "must be different",
        ),
        (
            {"CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE": "cap_core_runtime"},
            "must be different",
        ),
        (
            {
                "CAP_PG_ADMIN_DSN": "postgresql://fixture@fixture",
                "CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE": "fixture",
            },
            "must be different",
        ),
        (
            {
                "CAP_PG_ADMIN_DSN": "postgresql://fixture",
                "PGUSER": "cap_admin_login",
                "CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE": "cap_admin_login",
            },
            "must be different",
        ),
        (
            {
                "CAP_MIGRATION_USER": "cap_migration_login",
                "CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE": "cap_migration_login",
            },
            "must be different",
        ),
    ],
)
def test_demo_migration_rejects_reader_roles_before_connecting(
    monkeypatch: pytest.MonkeyPatch, overrides: dict[str, str], message: str
) -> None:
    def connect(*_: object, **__: object) -> None:
        pytest.fail("connected before the reader roles were validated")

    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setattr(psycopg.Connection, "connect", connect)
    _set_run_once_environment(monkeypatch)
    for name, value in overrides.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=message):
        _run_once()


def test_demo_migration_grants_audit_select_to_the_worker_reader_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_reader = "cap_automation_history_reader"
    reader = "cap_automation_approval_audit_reader"
    statements: list[str] = []

    class Connection:
        info = SimpleNamespace(transaction_status=TransactionStatus.INTRANS)

        def execute(
            self, statement: str | sql.Composable, params: object = None
        ) -> Connection:
            statements.append(
                statement.as_string(None)
                if isinstance(statement, sql.Composable)
                else statement
            )
            return self

        def fetchone(self) -> tuple[object, ...]:
            return (reader, False, False, False, False, False)

        def transaction(self) -> nullcontext[None]:
            return nullcontext()

        def __enter__(self) -> Connection:
            return self

        def __exit__(self, *_: object) -> None:
            return None

    def connect(*_: object, **__: object) -> Connection:
        return Connection()

    # One fake serves the admin, migration and approval-audit connections.
    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setattr(psycopg.Connection, "connect", connect)
    for name in (
        "migrate_core",
        "migrate_simulator_state",
        "migrate_twin_state",
        "migrate_automation_state",
    ):
        monkeypatch.setattr(f"cap_demo_runtime.migrate.{name}", lambda *_, **__: None)
    monkeypatch.setattr("cap_demo_runtime.migrate.Path.touch", lambda _: None)
    _set_run_once_environment(monkeypatch)

    _run_once()

    assert any(s.startswith(f'ALTER ROLE "{reader}" LOGIN') for s in statements)
    assert not [s for s in statements if "GRANT" in s and f'"{api_reader}"' in s]
    assert [s for s in statements if s.startswith("GRANT") and f'"{reader}"' in s] == [
        f'GRANT USAGE ON SCHEMA audit TO "{reader}"',
        f'GRANT SELECT ON TABLE audit."approval_records" TO "{reader}"',
        f'GRANT SELECT ON TABLE audit."approval_consumptions" TO "{reader}"',
        f'GRANT SELECT ON TABLE audit."approval_requests" TO "{reader}"',
    ]
    assert not [
        s for s in statements if "GRANT" in s and "approval_decision_idempotency" in s
    ]
