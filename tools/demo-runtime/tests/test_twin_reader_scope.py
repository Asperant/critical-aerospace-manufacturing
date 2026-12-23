from __future__ import annotations

import json
import sys
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[3] / "services/operations-bff/src"),
)
sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[3] / "services/operational-twin/src"),
)

from cap_demo_runtime import bff  # noqa: E402
from cap_demo_runtime.config import Settings  # noqa: E402
from operations_bff.actor import ActorContext  # noqa: E402
from operations_bff.facility_state import (  # noqa: E402
    FacilityStateQuery,
    FacilityStateService,
)
from operations_bff.overview import OverviewQuery, SourceUnavailable  # noqa: E402

AS_OF = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)


class _Result:
    def __init__(
        self,
        *,
        row: dict[str, Any] | None = None,
        rows: tuple[dict[str, Any], ...] = (),
    ) -> None:
        self.row = row
        self.rows = rows

    def fetchone(self) -> dict[str, Any] | None:
        return self.row

    def fetchall(self) -> tuple[dict[str, Any], ...]:
        return self.rows


class _Connection:
    def __init__(
        self,
        entity_rows: tuple[dict[str, Any], ...],
        *,
        projection_status: str = "FRESH",
        facility_snapshot: dict[str, Any] | None = None,
    ) -> None:
        self.entity_rows = entity_rows
        self.projection_status = projection_status
        self.facility_snapshot = facility_snapshot
        self.calls: list[tuple[str, object]] = []

    def __enter__(self) -> _Connection:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def transaction(self) -> AbstractContextManager[None]:
        return nullcontext()

    def execute(self, statement: str, params: object = ()) -> _Result:
        self.calls.append((statement, params))
        if "facility_snapshot" in statement:
            return _Result(row=self.facility_snapshot)
        if "projection_revision" in statement:
            return _Result(
                row={
                    "source_event_id": "EVENT-ALT-12",
                    "status": self.projection_status,
                    "updated_at": AS_OF,
                }
            )
        return _Result(rows=self.entity_rows)


def _lot(aggregate_id: str = "LOT-ALT-1") -> dict[str, Any]:
    return {
        "aggregate_type": "Lot",
        "aggregate_id": aggregate_id,
        "aggregate_version": 12,
        "source_revision": "CORE-LOT-12",
        "state": {
            "lifecycle_state": "IN_PRODUCTION",
            "execution_state": "QUEUED",
            "hold_state": "NONE",
            "route_position": {
                "route_id": "ROUTE-7",
                "visit_id": "VISIT-3",
                "position": 2,
                "operation_class_id": "FINISH-MACHINING",
            },
            "epistemic_class": "ACTUAL",
        },
    }


def _query(
    *,
    world_id: str = "ALT-WORLD",
    simulation_run_id: str | None = None,
    branch_id: str | None = "ALT-BRANCH",
    as_of: datetime | None = None,
) -> FacilityStateQuery:
    return FacilityStateQuery(
        world_id=world_id,
        simulation_run_id=simulation_run_id,
        branch_id=branch_id,
        as_of=as_of,
        actor=ActorContext("user-1", ("operator",), "ENV-1", world_id),
        correlation_id="corr-1",
    )


def _reader(
    monkeypatch: Any,
    rows: tuple[dict[str, Any], ...],
    *,
    projection_status: str = "FRESH",
    facility_snapshot: dict[str, Any] | None = None,
) -> tuple[bff.TwinReader, _Connection]:
    connection = _Connection(
        rows,
        projection_status=projection_status,
        facility_snapshot=facility_snapshot,
    )
    monkeypatch.setattr(bff, "_connection", lambda _settings: connection)
    return (
        bff.TwinReader(Settings(pg_dsn="postgresql://unused", world_id="DEMO-WORLD")),
        connection,
    )


def test_facility_reader_uses_requested_world_and_branch(monkeypatch: Any) -> None:
    reader, connection = _reader(monkeypatch, (_lot(),))
    query = _query()

    body = cast(
        dict[str, Any],
        FacilityStateService(reader).get(
            query, now=AS_OF, correlation_id=query.correlation_id
        ),
    )

    meta = body["meta"]
    facility = body["facility"]
    assert isinstance(meta, dict)
    assert isinstance(facility, dict)
    lots = facility["lots"]
    assert isinstance(lots, list)
    assert isinstance(lots[0], dict)
    assert connection.calls[0][0] == (
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
    )
    assert [params for _statement, params in connection.calls[1:]] == [
        ("ALT-WORLD", "ALT-BRANCH"),
        ("ALT-WORLD", "ALT-BRANCH"),
        (),
        ("ALT-WORLD", "ALT-BRANCH"),
        ("ALT-WORLD", "ALT-BRANCH"),
    ]
    assert meta["world"] == {
        "world_id": "ALT-WORLD",
        "branch_id": "ALT-BRANCH",
    }
    assert meta["as_of"] == AS_OF.isoformat().replace("+00:00", "Z")
    assert lots[0]["lot_id"] == "LOT-ALT-1"


def test_stale_twin_projection_is_returned_with_explicit_stale_freshness(
    monkeypatch: Any,
) -> None:
    contract_path = (
        Path(__file__).resolve().parents[3]
        / "services/manufacturing-core/contracts/v1/facility-state-snapshot.complete.json"
    )
    document = json.loads(contract_path.read_text(encoding="utf-8"))
    future = datetime.now(UTC) + timedelta(minutes=5)
    timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    document["world_id"] = "ALT-WORLD"
    document["simulation_context"].update(run_id="ALT-RUN", branch_id="ALT-BRANCH")
    document["snapshot_revision"] = "alt-snapshot-r1"
    document["snapshot_time"] = timestamp
    document["as_of"] = timestamp
    document["freshness"]["valid_until"] = future.isoformat().replace("+00:00", "Z")
    snapshot_row = {
        "document": document,
        "projection_status": "STALE",
        "freshness_status": "FRESH",
        "completeness_status": "COMPLETE",
        "snapshot_revision": "alt-snapshot-r1",
        "simulation_run_id": "ALT-RUN",
    }
    reader, connection = _reader(
        monkeypatch,
        (_lot(),),
        projection_status="STALE",
        facility_snapshot=snapshot_row,
    )
    query = _query()

    body = cast(
        dict[str, Any],
        FacilityStateService(reader).get(
            query, now=AS_OF, correlation_id=query.correlation_id
        ),
    )

    assert body["meta"]["freshness"] == "STALE"
    assert body["facility"]["lots"][0]["freshness"] == "STALE"
    assert not any(
        "projection_entity" in statement for statement, _ in connection.calls
    )
    assert (
        sum("facility_snapshot" in statement for statement, _ in connection.calls) == 1
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"projection_status": "FRESH"},
        {"completeness_status": "PARTIAL"},
        {"freshness_status": "STALE"},
        {"simulation_run_id": "OTHER-RUN"},
    ],
)
def test_stale_projection_rejects_unusable_last_snapshot(
    monkeypatch: Any, changes: dict[str, str]
) -> None:
    contract_path = (
        Path(__file__).resolve().parents[3]
        / "services/manufacturing-core/contracts/v1/facility-state-snapshot.complete.json"
    )
    document = json.loads(contract_path.read_text(encoding="utf-8"))
    future = datetime.now(UTC) + timedelta(minutes=5)
    timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    document["world_id"] = "ALT-WORLD"
    document["simulation_context"].update(run_id="ALT-RUN", branch_id="ALT-BRANCH")
    document["snapshot_revision"] = "alt-snapshot-r1"
    document["snapshot_time"] = timestamp
    document["as_of"] = timestamp
    document["freshness"]["valid_until"] = future.isoformat().replace("+00:00", "Z")
    row: dict[str, Any] = {
        "document": document,
        "projection_status": "STALE",
        "freshness_status": "FRESH",
        "completeness_status": "COMPLETE",
        "snapshot_revision": "alt-snapshot-r1",
        "simulation_run_id": "ALT-RUN",
    }
    row.update(changes)
    reader, _connection = _reader(
        monkeypatch,
        (_lot(),),
        projection_status="STALE",
        facility_snapshot=row,
    )

    with pytest.raises(SourceUnavailable):
        reader.read(_query())


def test_overview_reader_uses_requested_world_and_branch(monkeypatch: Any) -> None:
    held_lot = _lot()
    held_lot["state"].update(hold_id="HOLD-1", hold_reason="inspection")
    reader, connection = _reader(monkeypatch, (held_lot,))
    query = OverviewQuery(
        world_id="ALT-WORLD",
        simulation_run_id=None,
        branch_id="ALT-BRANCH",
        as_of=None,
        actor=ActorContext("user-1", ("operator",), "ENV-1", "ALT-WORLD"),
        correlation_id="corr-2",
    )

    snapshot = reader.read_overview(query)

    assert connection.calls[0][0] == (
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
    )
    assert [params for _statement, params in connection.calls[1:]] == [
        ("ALT-WORLD", "ALT-BRANCH"),
        ("ALT-WORLD", "ALT-BRANCH"),
    ]
    assert snapshot.items[0].subject_id == "LOT-ALT-1"


@pytest.mark.parametrize(
    "query",
    [
        _query(simulation_run_id="RUN-1"),
        _query(as_of=AS_OF),
        FacilityStateQuery(
            world_id="ALT-WORLD",
            simulation_run_id=None,
            branch_id="ALT-BRANCH",
            as_of=None,
            actor=ActorContext("user-1", ("operator",), "ENV-1", "OTHER-WORLD"),
            correlation_id="corr-3",
        ),
    ],
)
def test_unrepresented_or_mismatched_scope_is_unavailable(
    monkeypatch: Any, query: FacilityStateQuery
) -> None:
    reader, connection = _reader(monkeypatch, (_lot(),))

    with pytest.raises(SourceUnavailable):
        reader.read(query)

    if query.simulation_run_id is None:
        assert connection.calls == []
    else:
        assert len(connection.calls) == 3
        assert "projection_revision" in connection.calls[1][0]
        assert "facility_snapshot" in connection.calls[2][0]


def test_partial_twin_lot_is_not_filled_with_demo_defaults(monkeypatch: Any) -> None:
    partial = {
        "aggregate_type": "Lot",
        "aggregate_id": "LOT-PARTIAL",
        "aggregate_version": 1,
        "source_revision": "CORE-LOT-1",
        "state": {"hold_id": "HOLD-1", "epistemic_class": "OBSERVED"},
    }
    reader, _connection = _reader(monkeypatch, (partial,))

    with pytest.raises(SourceUnavailable):
        reader.read(_query())
