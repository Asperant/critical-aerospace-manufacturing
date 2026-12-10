"""Core-owned facts are read from canonical rows; simulator facts stay unknown."""

import json
from datetime import UTC, datetime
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


class _Connection:
    def __init__(self) -> None:
        self.queries: list[str] = []

    def execute(self, query: str) -> _Result:
        self.queries.append(query)
        if "FROM core.lot l" in query:
            return _Result(
                [
                    {
                        "lot_id": "LOT-1",
                        "core_revision": "lot-r4",
                        "state_revision": "state-r2",
                        "lifecycle_state": "IN_PRODUCTION",
                        "execution_state": "QUEUED",
                        "route_id": "ROUTE-1",
                        "active_hold_ids": ["HOLD-1"],
                    }
                ]
            )
        return _Result([{"equipment_id": "MILL-1", "core_revision": "eq-r1"}])


def _bound():
    request = FacilityStateQueryRequestV1(
        contract_version="core.facility-state-query.v1",
        world_id="WORLD-1",
        simulation_run_id="RUN-1",
        branch_id="PRIMARY",
        as_of_mode="CURRENT",
        as_of=None,
    )
    context = TrustedFacilityQueryContextV1(
        service_identity="operations-bff",
        authorized_scopes=frozenset({"core:facility-state:read"}),
        delegated_actor=None,
        world_id="WORLD-1",
        simulation_run_id="RUN-1",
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
