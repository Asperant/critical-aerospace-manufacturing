"""Checksum replay, SQL constraints and runtime privilege checks on PostgreSQL."""

import hashlib
from importlib.resources import files
from typing import LiteralString, cast

import psycopg
import pytest
from cap_event_consumer.migrate import VERSIONS, migrate
from conftest import Database
from psycopg import errors, sql
from psycopg.rows import DictRow, dict_row

pytestmark = pytest.mark.integration


def test_migration_replay(database: Database) -> None:
    with psycopg.Connection[DictRow].connect(
        database.migration_dsn, row_factory=dict_row
    ) as conn:
        conn.execute("SELECT 1")
        assert migrate(conn, "consumer", database.runtime_role) is False


def test_checksum_mismatch(database: Database) -> None:
    with (
        psycopg.Connection[DictRow].connect(
            database.migration_dsn, row_factory=dict_row
        ) as conn,
        conn.transaction(force_rollback=True),
    ):
        conn.execute("UPDATE consumer.consumer_schema_migration SET sha256 = 'bad'")
        with pytest.raises(ValueError, match="checksum mismatch"):
            migrate(conn, "consumer", database.runtime_role)


@pytest.mark.parametrize("scope,event", [("", "e"), ("s", " ")])
def test_nonblank_key(
    connection: psycopg.Connection[DictRow], scope: str, event: str
) -> None:
    with pytest.raises(errors.CheckViolation), connection.transaction():
        connection.execute(
            "INSERT INTO consumer.processed_message (consumer_scope,event_id) "
            "VALUES (%s,%s)",
            (scope, event),
        )


def test_primary_key(connection: psycopg.Connection[DictRow]) -> None:
    connection.execute(
        "INSERT INTO consumer.processed_message (consumer_scope,event_id) VALUES ('s','e')"
    )
    with pytest.raises(errors.UniqueViolation), connection.transaction():
        connection.execute(
            "INSERT INTO consumer.processed_message (consumer_scope,event_id) "
            "VALUES ('s','e')"
        )


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM consumer.processed_message",
        "UPDATE consumer.processed_message SET event_id = 'changed'",
        "SELECT * FROM consumer.consumer_schema_migration",
        "CREATE TABLE consumer.forbidden (id int)",
        # WP-EVT-004: quarantine and ReplayRun history is never deleted or rewritten.
        "DELETE FROM consumer.dead_letter",
        "UPDATE consumer.dead_letter SET payload = 'x'",
        "UPDATE consumer.dead_letter SET event_id = 'changed'",
        "DELETE FROM consumer.replay_run",
        "UPDATE consumer.replay_run SET world_id = 'other'",
    ],
)
def test_runtime_privileges(
    connection: psycopg.Connection[DictRow], statement: str
) -> None:
    with pytest.raises(errors.InsufficientPrivilege), connection.transaction():
        connection.execute(statement.encode())


def test_existing_0001_schema_is_upgraded_in_place(database: Database) -> None:
    """A consumer schema installed before WP-EVT-004 receives only 0002."""
    with psycopg.connect(database.admin_dsn, autocommit=True) as admin:
        owner = admin.execute(
            "SELECT pg_catalog.pg_get_userbyid(nspowner) FROM pg_namespace "
            "WHERE nspname = 'consumer'"
        ).fetchone()
        assert owner is not None
        admin.execute(
            sql.SQL("CREATE SCHEMA legacy AUTHORIZATION {}").format(
                sql.Identifier(owner[0])
            )
        )
    try:
        source = (
            files("cap_event_consumer")
            .joinpath("migrations/0001_processed_message.sql")
            .read_text()
        )
        with (
            psycopg.Connection[DictRow].connect(
                database.migration_dsn, row_factory=dict_row
            ) as conn,
            conn.transaction(),
        ):
            conn.execute(
                sql.SQL(cast(LiteralString, source)).format(
                    schema=sql.Identifier("legacy")
                )
            )
            conn.execute(
                "INSERT INTO legacy.consumer_schema_migration VALUES (%s, %s, %s)",
                (
                    "0001_processed_message",
                    hashlib.sha256(source.encode()).hexdigest(),
                    database.runtime_role,
                ),
            )
            # The grants the pre-WP-EVT-004 migrate() gave its runtime role.
            runtime = sql.Identifier(database.runtime_role)
            conn.execute(sql.SQL("GRANT USAGE ON SCHEMA legacy TO {}").format(runtime))
            conn.execute(
                sql.SQL(
                    "GRANT SELECT, INSERT ON legacy.processed_message TO {}"
                ).format(runtime)
            )
            conn.execute("INSERT INTO legacy.processed_message VALUES ('s', 'kept')")
            assert migrate(conn, "legacy", database.runtime_role) is True
            versions = conn.execute(
                "SELECT version FROM legacy.consumer_schema_migration ORDER BY version"
            ).fetchall()
            assert [row["version"] for row in versions] == list(VERSIONS)
            assert migrate(conn, "legacy", database.runtime_role) is False
        with psycopg.connect(database.runtime_dsn) as runtime:
            assert runtime.execute(
                "SELECT count(*) FROM legacy.processed_message"
            ).fetchone() == (1,)
            assert runtime.execute(
                "SELECT count(*) FROM legacy.dead_letter"
            ).fetchone() == (0,)
    finally:
        with psycopg.connect(database.admin_dsn, autocommit=True) as admin:
            admin.execute("DROP SCHEMA legacy CASCADE")


def test_unknown_or_reordered_ledger_is_refused(database: Database) -> None:
    with (
        psycopg.Connection[DictRow].connect(
            database.migration_dsn, row_factory=dict_row
        ) as conn,
        conn.transaction(force_rollback=True),
    ):
        conn.execute(
            "DELETE FROM consumer.consumer_schema_migration "
            "WHERE version = '0001_processed_message'"
        )
        with pytest.raises(ValueError, match="checksum mismatch"):
            migrate(conn, "consumer", database.runtime_role)
