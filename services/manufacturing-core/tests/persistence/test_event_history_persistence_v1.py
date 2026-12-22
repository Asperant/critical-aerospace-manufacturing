"""Read-only event-history pages against Core's retained PostgreSQL outbox."""

from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from conftest import Database
from manufacturing_core.event_history_v1 import (
    EventHistoryCursorV1,
    EventHistoryQueryV1,
    EventHistoryRequestV1,
)
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb

pytestmark = pytest.mark.integration


def _insert_event(
    connection: Connection[Any],
    *,
    event_id: str,
    outbox_id: str,
    created_at: datetime,
    run_id: str | None = None,
    branch_id: str | None = None,
) -> None:
    event = {
        "event_id": event_id,
        "producer": "manufacturing-core",
        "world_id": "WORLD-HISTORY",
        "correlation_id": "incident-history",
        "causation_id": None,
        "trace_id": "trace-history",
        "occurred_at": {"clock": "UTC", "value": created_at.isoformat()},
        "observed_at": created_at.isoformat(),
        "entity_refs": [
            {"entity_type": "Lot", "id": "LOT-HISTORY", "revision": event_id}
        ],
        "event_type": "production.lot-held",
        "schema_version": 1,
        "payload": {
            "event_type": "production.lot-held",
            "schema_version": 1,
            "aggregate_type": "Lot",
            "aggregate_id": "LOT-HISTORY",
            "aggregate_version": int(event_id.rsplit("-", 1)[1]),
            "lot_id": "LOT-HISTORY",
            "lot_revision": event_id,
            "material_hold_id": "HOLD-HISTORY",
            "reason": "test history",
        },
    }
    if run_id is not None:
        event["simulation_run_id"] = run_id
    if branch_id is not None:
        event["branch_id"] = branch_id
    connection.execute(
        "INSERT INTO core.outbox (outbox_id, event, occurred_at, created_at) "
        "VALUES (%s, %s, %s, %s)",
        (outbox_id, Jsonb(event), created_at, created_at),
    )


def test_history_pages_keep_boundary_and_exact_carried_run_branch_scope(
    database: Database,
) -> None:
    base = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    with Connection[DictRow].connect(
        database.runtime_dsn, row_factory=dict_row
    ) as connection:
        with connection.transaction():
            _insert_event(
                connection,
                event_id="event-1",
                outbox_id="outbox-1",
                created_at=base,
            )
            _insert_event(
                connection,
                event_id="event-2",
                outbox_id="outbox-2",
                created_at=base + timedelta(seconds=1),
                run_id="run-history",
                branch_id="branch-history",
            )
            _insert_event(
                connection,
                event_id="event-3",
                outbox_id="outbox-3",
                created_at=base + timedelta(seconds=2),
                run_id="other-run",
                branch_id="other-branch",
            )

        first = cast(
            dict[str, Any],
            EventHistoryQueryV1(connection).read(
                EventHistoryRequestV1(
                    contract_version="core.event-history.v1",
                    world_id="WORLD-HISTORY",
                    simulation_run_id="run-history",
                    branch_id="branch-history",
                    limit=1,
                )
            ),
        )
        assert [row["event"]["event_id"] for row in first["records"]] == ["event-1"]
        assert first["has_more"] is True
        cursor = EventHistoryCursorV1.model_validate(first["next_cursor"])

        with connection.transaction():
            _insert_event(
                connection,
                event_id="event-4",
                outbox_id="outbox-4",
                created_at=base + timedelta(seconds=3),
            )

        second = cast(
            dict[str, Any],
            EventHistoryQueryV1(connection).read(
                EventHistoryRequestV1(
                    contract_version="core.event-history.v1",
                    world_id="WORLD-HISTORY",
                    simulation_run_id="run-history",
                    branch_id="branch-history",
                    limit=1,
                    cursor=cursor,
                )
            ),
        )
        assert [row["event"]["event_id"] for row in second["records"]] == ["event-2"]
        assert second["has_more"] is False
        assert second["replay_boundary"] == first["replay_boundary"]
        assert "next_cursor" not in second
