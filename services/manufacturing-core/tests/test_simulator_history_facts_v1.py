from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import cast

import pytest
from manufacturing_core.simulator_history_facts_v1 import (
    SimulatorHistoryFactsRequestV1,
    SimulatorHistoryFactsUnavailable,
    query_simulator_history_facts_v1,
)


def _request(**changes: object) -> SimulatorHistoryFactsRequestV1:
    values: dict[str, object] = {
        "contract_version": "core.simulator-history-facts.v1",
        "order_id": "ORDER-1",
        "order_revision": "order-r4",
        "lot_id": "LOT-1",
        "lot_revision": "lot-r8",
        "route_id": "ROUTE-1",
        "route_revision": "route-r3",
        "dispatch_id": "DISPATCH-1",
        "world_id": "DEMO-WORLD",
        "simulation_run_id": "simrun-sha256:" + "a" * 64,
        "branch_id": "PRIMARY",
    }
    values.update(changes)
    return SimulatorHistoryFactsRequestV1.model_validate(values)


def _event() -> dict[str, object]:
    return {
        "event_id": "EVENT-1",
        "producer": "manufacturing-core",
        "world_id": "DEMO-WORLD",
        "correlation_id": "CORR-1",
        "causation_id": "CAUSE-1",
        "trace_id": "TRACE-1",
        "occurred_at": {"clock": "UTC", "value": "2026-12-21T12:00:00Z"},
        "observed_at": "2026-12-21T12:00:00Z",
        "entity_refs": [{"entity_type": "Lot", "id": "LOT-1", "revision": "lot-r8"}],
        "event_type": "production.lot-dispatch-authorized",
        "schema_version": 1,
        "payload": {
            "event_type": "production.lot-dispatch-authorized",
            "schema_version": 1,
            "aggregate_type": "Lot",
            "aggregate_id": "LOT-1",
            "aggregate_version": 8,
            "lot_id": "LOT-1",
            "lot_revision": "lot-r8",
            "dispatch_id": "DISPATCH-1",
        },
    }


class _Connection:
    def __init__(self, *, event: dict[str, object] | None = None) -> None:
        self.events = [event or _event()]
        self.statements: list[tuple[str, tuple[object, ...]]] = []

    def execute(self, statement: str, params: tuple[object, ...] = ()) -> _Connection:
        self.statements.append((statement, params))
        self._is_event_query = "FROM core.outbox" in statement
        return self

    def fetchone(self) -> dict[str, object] | None:
        return {
            "order_id": "ORDER-1",
            "order_revision": "order-r4",
            "route_id": "ROUTE-1",
            "route_revision": "route-r3",
            "lot_id": "LOT-1",
            "lot_revision": "lot-r8",
            "state_revision": "lot-r8",
            "lifecycle_state": "IN_PRODUCTION",
            "execution_state": "DISPATCHED",
            "held": False,
        }

    def fetchall(self) -> list[dict[str, object]]:
        return [
            {
                "event_id": event["event_id"],
                "event": event,
                "world_id": "DEMO-WORLD",
            }
            for event in self.events
        ]


def test_returns_exact_committed_lifecycle_and_dispatch_binding() -> None:
    connection = _Connection()
    request = _request()
    result = query_simulator_history_facts_v1(
        connection,
        request,
        expected_world_id="DEMO-WORLD",
        now=datetime(2026, 12, 21, 12, 1, tzinfo=UTC),
    )
    assert result.query_binding == request
    assert result.facts["lot"] == {
        "id": "LOT-1",
        "revision": "lot-r8",
        "lifecycle_state": "IN_PRODUCTION",
        "execution_state": "DISPATCHED",
        "held": False,
    }
    assert result.facts["dispatch"]["dispatch_id"] == "DISPATCH-1"
    assert result.facts["dispatch"]["event_id"] == "EVENT-1"
    assert result.core_snapshot_digest.startswith("sha256:")
    assert "READ ONLY" in connection.statements[0][0]
    digest_content = {
        "world_id": request.world_id,
        "query_binding": request.model_dump(mode="json"),
        "facts": result.facts,
    }
    expected = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(digest_content, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
    )
    assert result.core_snapshot_digest == expected


@pytest.mark.parametrize(
    ("changes", "expected_world", "error"),
    [
        ({"lot_revision": "lot-r7"}, "DEMO-WORLD", "CORE_REVISION_OR_ROUTE_MISMATCH"),
        (
            {"route_revision": "route-r2"},
            "DEMO-WORLD",
            "CORE_REVISION_OR_ROUTE_MISMATCH",
        ),
        ({}, "OTHER-WORLD", "WORLD_BINDING_MISMATCH"),
    ],
)
def test_rejects_context_and_revision_mismatches(
    changes: dict[str, object], expected_world: str, error: str
) -> None:
    with pytest.raises(SimulatorHistoryFactsUnavailable, match=error):
        query_simulator_history_facts_v1(
            _Connection(),
            _request(**changes),
            expected_world_id=expected_world,
            now=datetime(2026, 12, 21, 12, 1, tzinfo=UTC),
        )


def test_rejects_missing_committed_dispatch() -> None:
    connection = _Connection()
    connection.events = []
    with pytest.raises(
        SimulatorHistoryFactsUnavailable,
        match="DISPATCH_EVENT_MISSING_OR_AMBIGUOUS",
    ):
        query_simulator_history_facts_v1(
            connection,
            _request(),
            expected_world_id="DEMO-WORLD",
            now=datetime(2026, 12, 21, 12, 1, tzinfo=UTC),
        )


def test_rejects_wrong_dispatch_identity_and_duplicate_events() -> None:
    bad_event = _event()
    bad_payload = cast(dict[str, object], bad_event["payload"])
    bad_payload["dispatch_id"] = "OTHER-DISPATCH"
    bad_event["payload"] = bad_payload
    connection = _Connection(event=bad_event)
    with pytest.raises(
        SimulatorHistoryFactsUnavailable, match="DISPATCH_EVENT_BINDING_MISMATCH"
    ):
        query_simulator_history_facts_v1(
            connection,
            _request(),
            expected_world_id="DEMO-WORLD",
            now=datetime(2026, 12, 21, 12, 1, tzinfo=UTC),
        )
    connection = _Connection()
    connection.events.append(_event())
    with pytest.raises(
        SimulatorHistoryFactsUnavailable,
        match="DISPATCH_EVENT_MISSING_OR_AMBIGUOUS",
    ):
        query_simulator_history_facts_v1(
            connection,
            _request(),
            expected_world_id="DEMO-WORLD",
            now=datetime(2026, 12, 21, 12, 1, tzinfo=UTC),
        )
