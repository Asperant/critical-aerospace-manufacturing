from __future__ import annotations

from typing import cast

import psycopg
import pytest
from cap_demo_runtime.migrate import (
    _retry_database_startup,
    _simulator_sql,
    migrate_automation_state,
    migrate_simulator_state,
)
from psycopg import sql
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
    effect_delegated: list[str] = []

    def _fake_migrate_automation(
        _connection: object, writer_role: str, *, reader_role: str | None = None
    ) -> bool:
        delegated.append((writer_role, reader_role))
        return True

    def _fake_migrate_effect_ledger(_connection: object, writer_role: str) -> bool:
        effect_delegated.append(writer_role)
        return True

    monkeypatch.setattr(
        "cap_demo_runtime.migrate.migrate_automation", _fake_migrate_automation
    )
    monkeypatch.setattr(
        "cap_demo_runtime.migrate.migrate_effect_ledger", _fake_migrate_effect_ledger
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
        'CREATE SCHEMA IF NOT EXISTS "automation_effect" AUTHORIZATION "cap_migrator"',
        'REVOKE ALL ON SCHEMA "automation_effect" FROM PUBLIC',
    ]
    assert delegated == [("cap_automation_runtime", "cap_automation_history_reader")]
    assert effect_delegated == ["cap_automation_runtime"]
