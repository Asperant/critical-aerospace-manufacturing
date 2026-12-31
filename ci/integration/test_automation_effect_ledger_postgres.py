"""WP-AUTO-002 effect ledger on real PostgreSQL: durability, races and grants.

Real PostgreSQL only; no Core or Temporal. A "restart" is a new ledger and guard
over the same database, so this is not TEST-AUTO-RESTART-001 acceptance.
"""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any, LiteralString, cast

import psycopg
import pytest
from automation.command import command_digest
from automation.effect_ledger import LedgerEntry
from automation.effect_ledger_store import PostgresEffectLedger
from automation.migrate import migrate_effect_ledger
from automation.model import (
    ActionBinding,
    Reason,
    StateRevision,
    SubmitOutcome,
    SubmitStatus,
)
from automation.outcome import EffectRequest
from automation.submission import GuardedSubmitter
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import DictRow, dict_row

pytestmark = pytest.mark.integration

COMMAND = {"command_id": "cmd-1", "idempotency_key": "key-1"}
DIGEST = command_digest(COMMAND)


def _dsn(base: str, user: str, password: str, dbname: str) -> str:
    parsed = conninfo_to_dict(base)
    return make_conninfo(
        host=str(parsed.get("host", "127.0.0.1")),
        port=str(parsed.get("port", "5432")),
        dbname=dbname,
        user=user,
        password=password,
    )


def _binding(action_id: str) -> ActionBinding:
    return ActionBinding(
        action_id=action_id,
        world_id="DEMO-WORLD",
        environment_id="DEMO",
        proposal_id="prop-1",
        proposal_revision="prop-r1",
        plan_id="plan-1",
        plan_digest="sha256:" + "a" * 64,
        plan_producer_id="scheduler-service",
        command_type="PlaceLotOnHold",
        command_version=1,
        target_type="Lot",
        target_id="LOT-7",
        command_digest=DIGEST,
        state_basis=(StateRevision("Lot", "LOT-7", "lot-r9"),),
    )


def _request(binding: ActionBinding, command_id: str, key: str) -> EffectRequest:
    return EffectRequest(
        action_id=binding.action_id,
        world_id=binding.world_id,
        command_id=command_id,
        idempotency_key=key,
        command_digest=binding.command_digest,
        command_type=binding.command_type,
        target_type=binding.target_type,
        target_id=binding.target_id,
        material_hold_id="hold-1",
        hold_reason="quality",
    )


def _exercise(dsn: str) -> None:
    ledger = PostgresEffectLedger(dsn)
    first = _binding("act-1")
    identity = ("cmd-1", "key-1", DIGEST)

    assert ledger.get(first.world_id, first.action_id) is None
    with ThreadPoolExecutor(4) as pool:
        claims = list(
            pool.map(
                lambda _: PostgresEffectLedger(dsn).claim(first, identity), range(4)
            )
        )
    assert claims.count(True) == 1
    for other in (("cmd-1", "key-2", DIGEST), ("cmd-2", "key-1", DIGEST)):
        assert ledger.claim(_binding("act-2"), other) is False
        assert ledger.get(first.world_id, "act-2") is None

    # A new process sees the open claim and the guard stops before any port.
    reopened = PostgresEffectLedger(dsn)
    entry = reopened.get(first.world_id, first.action_id)
    assert entry == LedgerEntry("DEMO", identity)
    unused = cast(Any, object())
    refused = GuardedSubmitter(unused, unused, ledger=reopened).submit(
        first, COMMAND, now=datetime(2026, 12, 31, tzinfo=UTC)
    )
    assert not refused.sent
    assert refused.decision.reasons == (Reason.PRIOR_ATTEMPT_UNRESOLVED,)

    unresolved = SubmitOutcome(SubmitStatus.UNRESOLVED)
    ledger.record(first, identity, unresolved)
    entry = reopened.get(first.world_id, first.action_id)
    assert entry is not None and entry.outcome == unresolved

    ledger.record_verified(_request(first, "cmd-other", "key-1"), "evt-other")
    ledger.record_verified(_request(first, "cmd-1", "key-1"), "evt-1")
    verified = reopened.get(first.world_id, first.action_id)
    assert verified is not None and verified.core_event_id == "evt-1"
    assert verified.outcome == SubmitOutcome(SubmitStatus.ACCEPTED)
    ledger.record(first, identity, SubmitOutcome(SubmitStatus.REJECTED, "out-late"))
    ledger.record_verified(_request(first, "cmd-1", "key-1"), "evt-2")
    assert reopened.get(first.world_id, first.action_id) == verified


def test_effect_ledger_postgres_durability_and_least_privilege() -> None:
    admin_dsn = os.environ.get("CI_PG_DSN")
    if not admin_dsn:
        pytest.fail(
            "CI_PG_DSN is required; start services with ci/scripts/integration_services.sh up"
        )

    suffix = uuid.uuid4().hex[:8]
    db_name = f"cap_auto002_{suffix}"
    migrator = f"cap_auto2_mig_{suffix}"
    writer = f"cap_auto2_wrt_{suffix}"
    password = f"pw_{suffix}"

    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        for role in (migrator, writer):
            admin.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(password)
                )
            )
        admin.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(db_name), sql.Identifier(migrator)
            )
        )

    try:
        with psycopg.Connection[DictRow].connect(
            _dsn(admin_dsn, migrator, password, db_name), row_factory=dict_row
        ) as connection:
            with connection.transaction():
                connection.execute("CREATE SCHEMA automation_effect")
                assert migrate_effect_ledger(connection, writer) is True
            with connection.transaction():
                assert migrate_effect_ledger(connection, writer) is False

        writer_dsn = _dsn(admin_dsn, writer, password, db_name)
        _exercise(writer_dsn)

        forbidden: tuple[LiteralString, ...] = (
            "DELETE FROM automation_effect.effect_ledger",
            "TRUNCATE automation_effect.effect_ledger",
            "UPDATE automation_effect.effect_ledger SET command_id = 'x'",
            "CREATE TABLE automation_effect.forbidden (id int)",
        )
        with psycopg.connect(writer_dsn) as connection:
            for statement in forbidden:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    connection.execute(statement)
                connection.rollback()
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
                (db_name,),
            )
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name))
            )
            for role in (writer, migrator):
                admin.execute(
                    sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role))
                )
