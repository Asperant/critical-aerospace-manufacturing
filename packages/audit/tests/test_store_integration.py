"""Audit store against REAL PostgreSQL (WP-OBS-004, TEST-OBS-004-002: TEST-OBS-AUDITSEP, TEST-SEC-AUDIT).

A disposable database with two independent login roles (migration owner and
runtime) is created on the admin DSN of the infra profile and dropped
afterwards. Opt-in is explicit (CAP_AUDIT_TEST_DISPOSABLE=1) because the
fixture creates roles and a database. Missing infrastructure fails, never skips.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import secrets
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from cap_audit import (
    AuditRecordError,
    AuditStore,
    AuditStoreError,
    AuditUnavailable,
    DuplicateRecordError,
    digest,
    migrate,
)
from cap_observability.telemetry import JsonFormatter
from conftest import make
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class Database:
    admin_dsn: str
    migration_dsn: str
    runtime_dsn: str
    runtime_role: str


@pytest.fixture(scope="module")
def database() -> Iterator[Database]:
    admin_dsn = os.environ.get("CAP_PG_DSN")
    if not admin_dsn or os.environ.get("CAP_AUDIT_TEST_DISPOSABLE") != "1":
        pytest.fail(
            "CAP_PG_DSN (infra profile) and CAP_AUDIT_TEST_DISPOSABLE=1 are required"
        )
    name = "audit_test_" + uuid.uuid4().hex[:12]
    migration_role, runtime_role = name + "_migration", name + "_runtime"
    passwords = {
        migration_role: secrets.token_urlsafe(24),
        runtime_role: secrets.token_urlsafe(24),
    }
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        try:
            for role, password in passwords.items():
                admin.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                        "NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS"
                    ).format(sql.Identifier(role), sql.Literal(password))
                )
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            admin.execute(
                sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                    sql.Identifier(name), sql.Identifier(migration_role)
                )
            )
            yield Database(
                admin_dsn=make_conninfo(admin_dsn, dbname=name),
                migration_dsn=make_conninfo(
                    admin_dsn,
                    dbname=name,
                    user=migration_role,
                    password=passwords[migration_role],
                ),
                runtime_dsn=make_conninfo(
                    admin_dsn,
                    dbname=name,
                    user=runtime_role,
                    password=passwords[runtime_role],
                ),
                runtime_role=runtime_role,
            )
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(name)
                )
            )
            for role in passwords:
                admin.execute(
                    sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role))
                )


@pytest.fixture(scope="module")
def store(database: Database) -> Iterator[AuditStore]:
    assert migrate(database.migration_dsn, database.runtime_role) is True
    result = AuditStore.connect(database.runtime_dsn)
    yield result
    result.close()


def test_migration_replay_is_verified(database: Database, store: AuditStore) -> None:
    assert migrate(database.migration_dsn, database.runtime_role) is False
    with pytest.raises(AuditStoreError, match="missing"):
        migrate(database.migration_dsn, database.runtime_role + "_other")
    with pytest.raises(AuditStoreError, match="must differ"):
        migrate(
            database.migration_dsn,
            str(conninfo_to_dict(database.migration_dsn)["user"]),
        )


def test_append_get_and_query(store: AuditStore) -> None:
    record = make(action_id="ACT-q-" + uuid.uuid4().hex[:8])
    receipt = store.append(record)
    assert receipt.record_sha256 == digest(record)
    stored = store.get(record["record_id"])
    assert stored is not None and stored.record == record
    assert [r.record for r in store.query(action_id=record["action_id"])] == [record]
    by_actor = store.query(
        actor_id="svc-automation", category="PROTECTED_COMMAND", limit=1000
    )
    assert record["record_id"] in {r.receipt.record_id for r in by_actor}
    now = datetime.now(UTC)
    assert (
        store.query(action_id=record["action_id"], since=now + timedelta(minutes=1))
        == []
    )
    page = store.query(after_sequence=receipt.sequence - 1, limit=1)
    assert page[0].receipt == receipt


def test_numbers_survive_exactly(store: AuditStore) -> None:
    record = make()
    record["plan"]["quantity"] = 1e2
    record["plan"]["tolerance_mm"] = 0.1
    store.append(record)
    stored = store.get(record["record_id"])
    assert stored is not None and stored.record == record


def test_append_is_idempotent_but_write_once(store: AuditStore) -> None:
    record = make()
    first = store.append(record)
    assert store.append(record) == first
    with pytest.raises(DuplicateRecordError):
        store.append({**record, "action_id": "ACT-other"})


def test_incomplete_record_is_never_stored(store: AuditStore) -> None:
    record = make()
    del record["approval"]
    with pytest.raises(AuditRecordError):
        store.append(record)
    assert store.get(record["record_id"]) is None


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit.protected_action_record SET action_id = 'tampered'",
        "DELETE FROM audit.protected_action_record",
        "TRUNCATE audit.protected_action_record",
    ],
)
@pytest.mark.parametrize("identity", ["runtime", "owner"])
def test_records_are_tamper_restricted(
    database: Database, store: AuditStore, statement: str, identity: str
) -> None:
    store.append(make())
    dsn = database.runtime_dsn if identity == "runtime" else database.migration_dsn
    with psycopg.connect(dsn) as conn, conn.cursor() as cursor:
        before = cursor.execute(
            "SELECT count(*) FROM audit.protected_action_record"
        ).fetchone()
        conn.commit()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute(statement)  # pyright: ignore[reportArgumentType]
        conn.rollback()
        after = cursor.execute(
            "SELECT count(*) FROM audit.protected_action_record"
        ).fetchone()
    assert before == after


def test_database_enforces_digest_and_completeness(
    database: Database, store: AuditStore
) -> None:
    """A writer bypassing the Python API still cannot store a forged or partial row."""
    record = make()
    text = json.dumps(record, sort_keys=True, separators=(",", ":"))
    columns = (
        "INSERT INTO audit.protected_action_record (record_id, category, action_id, actor_id, "
        "world_id, environment_id, outcome, record_canonical, record_sha256) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
    )
    values = [
        record["record_id"],
        record["category"],
        record["action_id"],
        record["actor"]["id"],
        record["world"]["world_id"],
        record["environment_id"],
        "VERIFIED",
        text,
        "0" * 64,
    ]
    partial = {k: v for k, v in record.items() if k != "policy"}
    partial_text = json.dumps(partial, sort_keys=True, separators=(",", ":"))
    with psycopg.connect(database.runtime_dsn) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(columns, values)  # forged digest
        conn.rollback()
        values[7], values[8] = partial_text, digest(partial)
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(columns, values)  # AUD-N2: no policy result
        conn.rollback()
        executed = {k: v for k, v in record.items() if k != "command"}
        values[7] = json.dumps(executed, sort_keys=True, separators=(",", ":"))
        values[8] = digest(executed)
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(columns, values)  # executed without the exact command
        conn.rollback()


def test_append_fails_closed_when_store_unavailable(database: Database) -> None:
    closed = AuditStore.connect(database.runtime_dsn)
    closed.close()
    record = make()
    with pytest.raises(AuditUnavailable):
        closed.append(record)
    with pytest.raises(AuditUnavailable):
        AuditStore.connect(make_conninfo(database.runtime_dsn, port=1))


def test_telemetry_rotation_does_not_erase_audit(
    database: Database, store: AuditStore, tmp_path: Path
) -> None:
    """TEST-OBS-AUDITSEP (NFR-OBS-007, AUD-N5): rotating and purging every
    telemetry log of the protected actions leaves their audit records intact."""
    log_path = tmp_path / "service.log"
    handler = logging.handlers.RotatingFileHandler(
        log_path, maxBytes=2048, backupCount=1
    )
    handler.setFormatter(
        JsonFormatter(
            {
                "service.name": "automation",
                "service.version": "0.1.0",
                "deployment.environment.name": "integration-host",
                "cap.environment.class": "INTEGRATION",
            }
        )
    )
    logger = logging.getLogger("cap.audit-separation-test")
    logger.propagate = False
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    action = "ACT-sep-" + uuid.uuid4().hex[:8]
    written: dict[str, str] = {}
    try:
        for index in range(40):
            record = make(action_id=action)
            written[record["record_id"]] = store.append(record).record_sha256
            logger.info(
                "protected action executed",
                extra={
                    "event_name": "automation.command.executed",
                    "attributes": {"index": index},
                },
            )
    finally:
        logger.removeHandler(handler)
        handler.close()
    logs = sorted(tmp_path.glob("service.log*"))
    assert len(logs) == 2, "rotation must have discarded older telemetry"
    first_line: dict[str, Any] = json.loads(logs[0].read_text().splitlines()[0])
    assert first_line["message"] == "protected action executed"
    for path in logs:
        path.unlink()  # telemetry retention expiry: every log is gone
    assert not list(tmp_path.iterdir())

    fresh = AuditStore.connect(database.runtime_dsn)
    try:
        survived = fresh.query(action_id=action, limit=1000)
    finally:
        fresh.close()
    assert {r.receipt.record_id: r.receipt.record_sha256 for r in survived} == written
