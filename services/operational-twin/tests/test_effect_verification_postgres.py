"""Real PostgreSQL persistence path for the Twin effect verification view."""

# pyright: reportMissingImports=false, reportUnknownArgumentType=false, reportUnknownMemberType=false, reportUnknownParameterType=false, reportUnknownVariableType=false, reportOptionalMemberAccess=false

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, LiteralString, cast

import psycopg
import pytest
from operational_twin import (
    EFFECT_VERIFICATION_READ,
    EffectStatus,
    EffectVerificationAPI,
    PostgresProjectionStore,
    ProjectionEvent,
    ProjectionState,
    Projector,
    TwinReadContext,
)
from psycopg import sql
from psycopg.conninfo import make_conninfo

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def twin_effect_database_dsn() -> Iterator[str]:
    admin_dsn = os.environ.get("CI_PG_DSN")
    if not admin_dsn or os.environ.get("TWIN_TEST_DISPOSABLE") != "1":
        pytest.fail("real disposable CI PostgreSQL DSN and explicit opt-in required")
    name = "twin_effect_test_" + uuid.uuid4().hex[:12]
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    dsn = make_conninfo(admin_dsn, dbname=name)
    try:
        with psycopg.connect(dsn) as connection:
            for migration_path in sorted(
                (Path(__file__).parents[1] / "migrations").glob("*.sql")
            ):
                migration = migration_path.read_text(encoding="utf-8")
                for statement in migration.split(";\n"):
                    if statement.strip():
                        connection.execute(sql.SQL(cast(LiteralString, statement)))
        yield dsn
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )


def test_postgres_query_verifies_exact_applied_core_event_and_projection(
    twin_effect_database_dsn: str,
) -> None:
    store = PostgresProjectionStore("twin-effect-verification-test")
    projector = Projector(ProjectionState("PRIMARY", "PRIMARY"))
    payload = {
        "event_type": "production.lot-held",
        "schema_version": 2,
        "aggregate_type": "Lot",
        "aggregate_id": "LOT-1",
        "aggregate_version": 1,
        "lot_id": "LOT-1",
        "lot_revision": "CORE-REV-1",
        "material_hold_id": "HOLD-1",
        "reason": "NDT anomaly",
    }
    event = ProjectionEvent(
        event_id="CORE-EVENT-1",
        event_type="production.lot-held",
        world_id="PRIMARY",
        aggregate_type="Lot",
        aggregate_id="LOT-1",
        aggregate_version=1,
        payload=payload,
        branch_id="PRIMARY",
    )
    core_event: dict[str, Any] = {
        "event_id": event.event_id,
        "event_type": event.event_type,
        "producer": "manufacturing-core",
        "causation_id": "CMD-PLACE-HOLD-1",
        "world_id": event.world_id,
        "schema_version": 2,
        "payload": payload,
    }
    with (
        psycopg.connect(twin_effect_database_dsn) as connection,
        connection.transaction(),
    ):
        store.apply(connection, projector, event)
        api = EffectVerificationAPI(
            lambda event_id,
            world_id,
            branch_id,
            aggregate_type,
            aggregate_id,
            version: store.query_effect_projection(
                connection,
                event_id=event_id,
                world_id=world_id,
                branch_id=branch_id,
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                aggregate_version=version,
            ),
            {"automation-service": frozenset({EFFECT_VERIFICATION_READ})},
        )
        result = api.verify_effect(
            TwinReadContext(
                "automation-service", frozenset({EFFECT_VERIFICATION_READ})
            ),
            core_event,
            branch_id="PRIMARY",
        )
        assert result.status is EffectStatus.VERIFIED
        assert result.reason_code == "TWIN_EFFECT_MATCHED"
        assert result.command_id == "CMD-PLACE-HOLD-1"

        missing_event = dict(core_event, event_id="CORE-EVENT-MISSING")
        missing_result = api.verify_effect(
            TwinReadContext(
                "automation-service", frozenset({EFFECT_VERIFICATION_READ})
            ),
            missing_event,
            branch_id="PRIMARY",
        )
        assert missing_result.status is EffectStatus.MISMATCH
        assert missing_result.reason_code == "TWIN_EVENT_NOT_IN_APPLIED_LEDGER"
