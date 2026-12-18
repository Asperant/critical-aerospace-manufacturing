"""Core-owned facts are read from canonical rows; simulator facts stay unknown."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator
from manufacturing_core.facility_state_http_v1 import (
    FacilityStateQueryRequestV1,
    TrustedFacilityQueryContextV1,
    bind_core_facility_state_query_v1,
)
from manufacturing_core.facility_state_v1 import query_core_facility_state_v1


class _Result:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[dict[str, object]]:
        return self._rows

    def fetchone(self) -> dict[str, object] | None:
        return self._rows[0] if self._rows else None


class _Connection:
    def __init__(self) -> None:
        self.queries: list[str] = []
        self.physical_row: dict[str, object] | None = None

    def execute(self, query: str, params: tuple[object, ...] | None = None) -> _Result:
        self.queries.append(query)
        if "to_regclass" in query:
            return _Result([{"relation": "simulator.physical_state_snapshot"}])
        if "simulator.physical_state_snapshot" in query:
            return _Result([] if self.physical_row is None else [self.physical_row])
        if "FROM core.lot l" in query:
            return _Result(
                [
                    {
                        "lot_id": "LOT-1",
                        "core_revision": "lot-r4",
                        "state_revision": "state-r2",
                        "lifecycle_state": "IN_PRODUCTION",
                        "execution_state": "QUEUED",
                        "order_id": "ORDER-1",
                        "order_revision": "order-r1",
                        "route_id": "ROUTE-1",
                        "active_hold_ids": ["HOLD-1"],
                    }
                ]
            )
        if "FROM core.equipment e" in query:
            return _Result([{"equipment_id": "MILL-1", "core_revision": "eq-r1"}])
        if "FROM core.manufacturing_route r" in query:
            return _Result(
                [
                    {
                        "route_id": "ROUTE-1",
                        "route_revision": "route-r1",
                        "visit_id": "VISIT-1",
                        "visit_revision": "visit-r1",
                        "position": 0,
                        "operation_class_id": "MILL",
                        "equipment_id": "MILL-1",
                    }
                ]
            )
        return _Result([])


def _bound(simulation_run_id: str | None = "RUN-1"):
    request = FacilityStateQueryRequestV1(
        contract_version="core.facility-state-query.v1",
        world_id="WORLD-1",
        simulation_run_id=simulation_run_id,
        branch_id="PRIMARY",
        as_of_mode="CURRENT",
        as_of=None,
    )
    context = TrustedFacilityQueryContextV1(
        service_identity="operations-bff",
        authorized_scopes=frozenset({"core:facility-state:read"}),
        delegated_actor=None,
        world_id="WORLD-1",
        simulation_run_id=simulation_run_id,
        branch_id="PRIMARY",
        as_of_mode="CURRENT",
        as_of=None,
        correlation_id="corr-1",
        causation_id=None,
        trace_id="trace-1",
    )
    return bind_core_facility_state_query_v1(
        request,
        path_world_id="WORLD-1",
        trusted_context=context,
    )


def test_core_query_preserves_canonical_dimensions_and_unknown_physical_facts() -> None:
    result = query_core_facility_state_v1(_bound(), _Connection())
    payload = cast(dict[str, Any], result.as_contract())
    schema = json.loads(
        (
            Path(__file__).parents[1]
            / "contracts"
            / "v1"
            / "facility-state-snapshot.v1.schema.json"
        ).read_text(encoding="utf-8")
    )

    Draft202012Validator(schema).validate(payload)
    assert payload["contract_version"] == "core.facility-state-snapshot.v1"
    assert payload["completeness"]["status"] == "PARTIAL"
    assert payload["freshness"]["status"] == "UNKNOWN"
    assert payload["lots"][0]["core_revision"] == "lot-r4"
    assert payload["lots"][0]["lifecycle_state"] == "IN_PRODUCTION"
    assert payload["lots"][0]["execution_state"] == "QUEUED"
    assert payload["lots"][0]["active_hold_ids"] == ["HOLD-1"]
    assert payload["lots"][0]["route_position"] is None
    assert payload["equipment"][0]["core_revision"] == "eq-r1"
    assert payload["equipment"][0]["equipment_state"] is None
    assert payload["equipment"][0]["maintenance_state"] is None
    assert any(
        "lots.LOT-1.route_position" in fact
        for fact in payload["completeness"]["missing_facts"]
    )


def test_core_query_rejects_as_of_without_temporal_canonical_storage() -> None:
    bound = _bound()
    request = bound.request.model_copy(
        update={"as_of_mode": "AS_OF", "as_of": datetime.now(UTC)}
    )
    context = bound.context
    rebound = bind_core_facility_state_query_v1(
        request,
        path_world_id="WORLD-1",
        trusted_context=context.__class__(
            **{**context.__dict__, "as_of_mode": "AS_OF", "as_of": request.as_of}
        ),
    )
    try:
        query_core_facility_state_v1(rebound, _Connection())
    except ValueError as exc:
        assert str(exc) == "HISTORICAL_SNAPSHOT_UNAVAILABLE"
    else:
        raise AssertionError("historical state was returned from a current-only store")


def test_core_query_assembles_only_a_digest_and_revision_bound_simulator_cut() -> None:
    connection = _Connection()
    payload: dict[str, Any] = {
        "contract_version": "simulator.physical-facility-state.v1",
        "world_id": "WORLD-1",
        "simulation_run_id": "RUN-1",
        "branch_id": "PRIMARY",
        "state_revision": "sim-state-r9",
        "simulation_time": 9,
        "captured_at": (datetime.now(UTC) - timedelta(seconds=2)).isoformat(),
        "lots": [
            {
                "lot_id": "LOT-1",
                "order_id": "ORDER-1",
                "local_revision": "sim-lot-r8",
                "lifecycle": "IN_PRODUCTION",
                "execution_state": "PROCESSING",
                "held": True,
                "rework_count": 0,
                "route_position": {
                    "route_id": "ROUTE-1",
                    "route_revision": "route-r1",
                    "visit_id": "VISIT-1",
                    "position": 0,
                    "operation_class": "MILL",
                },
            }
        ],
        "equipment": [
            {
                "equipment_id": "MILL-1",
                "operational_state": "BUSY",
                "maintenance_activity": "NONE",
                "assigned_lot_id": "LOT-1",
            }
        ],
        "replay_checkpoint": {
            "scenario": {"scenario_id": "normal-operation-v1"},
            "seed": 19,
            "processed_events": 9,
            "event_sequence_digest": "events-r9",
            "final_state_digest": "sim-state-r9",
        },
        "canonical_bindings": {
            "world_id": "WORLD-1",
            "simulation_run_id": "RUN-1",
            "branch_id": "PRIMARY",
            "lots": [
                {
                    "lot_id": "LOT-1",
                    "core_revision": "lot-r4",
                    "order_id": "ORDER-1",
                    "order_revision": "order-r1",
                    "route_id": "ROUTE-1",
                    "component_ids": [],
                    "active_hold_ids": ["HOLD-1"],
                }
            ],
            "routes": [
                {
                    "route_id": "ROUTE-1",
                    "core_revision": "route-r1",
                    "visits": [
                        {
                            "visit_id": "VISIT-1",
                            "core_revision": "visit-r1",
                            "position": 0,
                            "operation_class_id": "MILL",
                            "equipment_id": "MILL-1",
                        }
                    ],
                }
            ],
            "equipment": [{"equipment_id": "MILL-1", "core_revision": "eq-r1"}],
            "components": [],
        },
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    connection.physical_row = {
        "payload": payload,
        "payload_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
    }

    result = query_core_facility_state_v1(_bound(), connection)
    document = cast(dict[str, Any], result.as_contract())
    schema = json.loads(
        (
            Path(__file__).parents[1]
            / "contracts"
            / "v1"
            / "facility-state-snapshot.v1.schema.json"
        ).read_text(encoding="utf-8")
    )
    Draft202012Validator(schema).validate(document)

    assert document["completeness"] == {"status": "COMPLETE", "missing_facts": []}
    assert document["freshness"]["status"] == "FRESH"
    assert document["freshness"]["valid_until"] is not None
    assert document["lots"][0]["core_revision"] == "lot-r4"
    assert document["lots"][0]["simulator_revision"] == "sim-lot-r8"
    assert document["lots"][0]["route_position"]["visit_id"] == "VISIT-1"
    assert document["equipment"][0]["simulator_revision"] == "sim-state-r9"
    assert len({source["source_id"] for source in document["sources"]}) == len(
        document["sources"]
    )

    latest = cast(
        dict[str, Any],
        query_core_facility_state_v1(_bound(None), connection).as_contract(),
    )
    assert latest["simulation_context"]["run_id"] == "RUN-1"
    assert any(
        "WHERE world_id=%s AND branch_id=%s" in query for query in connection.queries
    )

    payload["captured_at"] = (datetime.now(UTC) - timedelta(minutes=6)).isoformat()
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    connection.physical_row = {
        "payload": payload,
        "payload_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
    }
    stale = cast(
        dict[str, Any],
        query_core_facility_state_v1(_bound(), connection).as_contract(),
    )
    assert stale["freshness"]["status"] != "FRESH"
    assert stale["completeness"]["status"] == "PARTIAL"

    payload["canonical_bindings"]["lots"][0]["active_hold_ids"] = ["OLD-HOLD"]
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    connection.physical_row = {
        "payload": payload,
        "payload_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
    }
    stale = cast(
        dict[str, Any], query_core_facility_state_v1(_bound(), connection).as_contract()
    )
    assert stale["completeness"]["status"] == "PARTIAL"
    assert stale["lots"][0]["simulator_revision"] is None
