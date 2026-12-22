from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from manufacturing_simulator import fifo
from manufacturing_simulator.operations import (
    CoreEquipmentBindingV1,
    CoreFacilityBindingsV1,
    CoreLotBindingV1,
    CoreRouteBindingV1,
    CoreVisitBindingV1,
    EquipmentSpec,
    FacilityConfig,
    LotSpec,
    OperationalFacility,
    PhysicalStateStoreError,
    ReplayCheckpointV1,
    RouteSpec,
    VisitSpec,
    capture_core_facility_bindings_v1,
    persist_physical_state_v1,
    physical_state_document_v1,
    publish_physical_state_v1,
    scenario_config,
)

SCHEMA = (
    Path(__file__).parents[1] / "contracts/v1/physical-facility-state.v1.schema.json"
)


class _Result:
    def __init__(self, row: Any) -> None:
        self._row = row

    def fetchall(self) -> list[Any]:
        if self._row is None:
            return []
        return self._row if isinstance(self._row, list) else [self._row]

    def fetchone(self) -> Any:
        return self._row


class _Store:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str, str], dict[str, Any]] = {}

    def execute(self, query: str, params: tuple[Any, ...]) -> _Result:
        if query.startswith("INSERT"):
            world, run, branch, revision, sim_time, captured, payload, digest = params
            key = (world, run, branch, revision)
            if key in self.rows:
                return _Result(None)
            self.rows[key] = {
                "payload": json.loads(payload),
                "payload_sha256": digest,
                "simulation_time": sim_time,
                "captured_at": captured,
            }
            return _Result({"payload_sha256": digest})
        if "SELECT payload_sha256" in query:
            row = self.rows.get(tuple(params))
            return _Result(None if row is None else row)
        world, run, branch = params
        candidates = [
            row
            for (row_world, row_run, row_branch, _), row in self.rows.items()
            if (row_world, row_run, row_branch) == (world, run, branch)
        ]
        return _Result(
            None
            if not candidates
            else max(candidates, key=lambda row: row["simulation_time"])
        )


def _document(*, captured_at: datetime | None = None) -> dict[str, Any]:
    cfg = FacilityConfig(
        world_id="WORLD-1",
        equipment=(EquipmentSpec("M1", ("MILL",)),),
        routes=(RouteSpec("R1", "R1-r1", (VisitSpec("V1", "MILL", ("M1",), 2),)),),
        lots=(LotSpec("L1", "O1", "R1"),),
    )
    scenario = scenario_config(cfg, seed=19, horizon=10, scenario_id="S1")
    facility = OperationalFacility(cfg, provider=fifo())
    view = facility.physical_view(0, simulation_run_id="RUN-1", branch_id="PRIMARY")
    checkpoint = ReplayCheckpointV1(
        scenario=asdict(scenario),
        seed=19,
        processed_events=0,
        event_sequence_digest="sha256:events-1",
        final_state_digest="sha256:state-1",
    )
    return physical_state_document_v1(
        view,
        checkpoint,
        CoreFacilityBindingsV1(
            world_id="WORLD-1",
            simulation_run_id="RUN-1",
            branch_id="PRIMARY",
            lots=(
                CoreLotBindingV1(
                    lot_id="L1",
                    core_revision="lot-r1",
                    order_id="O1",
                    order_revision="order-r1",
                    route_id="R1",
                    component_ids=(),
                    active_hold_ids=(),
                ),
            ),
            routes=(
                CoreRouteBindingV1(
                    route_id="R1",
                    core_revision="R1-r1",
                    visits=(
                        CoreVisitBindingV1(
                            visit_id="V1",
                            core_revision="visit-r1",
                            position=0,
                            operation_class_id="MILL",
                            equipment_id="M1",
                        ),
                    ),
                ),
            ),
            equipment=(CoreEquipmentBindingV1("M1", "equipment-r1"),),
            components=(),
        ),
        captured_at=captured_at or datetime(2026, 12, 17, tzinfo=UTC),
    )


def test_document_matches_versioned_contract_and_excludes_unmodeled_data() -> None:
    document = _document()
    schema = json.loads(SCHEMA.read_text())
    jsonschema.validate(document, schema)
    assert document["branch_id"] == "PRIMARY"
    assert document["replay_checkpoint"]["scenario"]
    assert all(
        "health" not in item and "usage" not in item for item in document["equipment"]
    )
    assert "oracle" not in json.dumps(document).lower()


def test_append_is_idempotent_only_for_the_identical_revision_document() -> None:
    store = _Store()
    document = _document()
    first_digest = persist_physical_state_v1(store, document)
    assert persist_physical_state_v1(store, document) == first_digest

    changed = _document(captured_at=datetime(2026, 12, 17, 0, 0, 1, tzinfo=UTC))
    with pytest.raises(PhysicalStateStoreError, match="REVISION_CONTENT_CONFLICT"):
        persist_physical_state_v1(store, changed)


def test_latest_read_is_exactly_bound_to_world_run_and_branch() -> None:
    from manufacturing_simulator.operations import read_latest_physical_state_v1

    store = _Store()
    document = _document()
    persist_physical_state_v1(store, document)
    assert (
        read_latest_physical_state_v1(
            store, world_id="WORLD-1", simulation_run_id="RUN-1", branch_id="PRIMARY"
        )
        == document
    )
    assert (
        read_latest_physical_state_v1(
            store,
            world_id="WORLD-1",
            simulation_run_id="OTHER-RUN",
            branch_id="PRIMARY",
        )
        is None
    )


def test_malformed_payload_and_digest_mismatch_fail_closed() -> None:
    store = _Store()
    document = _document()
    persist_physical_state_v1(store, document)
    key = ("WORLD-1", "RUN-1", "PRIMARY", document["state_revision"])
    store.rows[key]["payload"]["branch_id"] = "OTHER"
    from manufacturing_simulator.operations import read_latest_physical_state_v1

    with pytest.raises(PhysicalStateStoreError, match="SNAPSHOT_DIGEST_MISMATCH"):
        read_latest_physical_state_v1(
            store, world_id="WORLD-1", simulation_run_id="RUN-1", branch_id="PRIMARY"
        )


def test_replay_checkpoint_rejects_oracle_only_fields() -> None:
    with pytest.raises(PhysicalStateStoreError, match="EVALUATOR_DATA_FORBIDDEN"):
        _document_with_checkpoint(
            {"scenario": {"oracle_labels": ["hidden"]}},
        )


def test_core_binding_capture_reads_canonical_identities_and_revisions() -> None:
    class CoreRows:
        def execute(self, query: str) -> _Result:
            if "FROM core.lot l" in query:
                return _Result(
                    [
                        {
                            "lot_id": "L1",
                            "core_revision": "lot-r2",
                            "order_id": "O1",
                            "order_revision": "order-r3",
                            "route_id": "R1",
                            "active_hold_ids": [],
                        }
                    ]
                )
            if "FROM core.manufacturing_route r" in query:
                return _Result(
                    [
                        {
                            "route_id": "R1",
                            "route_revision": "route-r1",
                            "visit_id": "V1",
                            "visit_revision": "visit-r2",
                            "position": 0,
                            "operation_class_id": "MILL",
                            "equipment_id": "M1",
                        }
                    ]
                )
            if "FROM core.equipment e" in query:
                return _Result([{"equipment_id": "M1", "core_revision": "eq-r1"}])
            return _Result(
                [
                    {
                        "component_id": "C1",
                        "core_revision": "component-r4",
                        "lot_id": "L1",
                    }
                ]
            )

    bindings = capture_core_facility_bindings_v1(
        CoreRows(), world_id="WORLD-1", simulation_run_id="RUN-1", branch_id="PRIMARY"
    )

    assert bindings.lots[0].component_ids == ("C1",)
    assert bindings.lots[0].core_revision == "lot-r2"
    assert bindings.routes[0].visits[0].core_revision == "visit-r2"
    assert bindings.equipment[0].core_revision == "eq-r1"
    assert bindings.components[0].lot_id == "L1"


def test_publish_captures_core_and_persists_in_one_repeatable_read_transaction() -> (
    None
):
    class ProducerStore(_Store):
        def __init__(self) -> None:
            super().__init__()
            self.statements: list[str] = []

        def execute(self, query: str, params: tuple[Any, ...] = ()) -> _Result:
            self.statements.append(query)
            if query.startswith("SET TRANSACTION"):
                return _Result(None)
            if "FROM core.lot l" in query:
                return _Result(
                    [
                        {
                            "lot_id": "L1",
                            "core_revision": "lot-r1",
                            "order_id": "O1",
                            "order_revision": "order-r1",
                            "route_id": "R1",
                            "active_hold_ids": [],
                        }
                    ]
                )
            if "FROM core.manufacturing_route r" in query:
                return _Result(
                    [
                        {
                            "route_id": "R1",
                            "route_revision": "R1-r1",
                            "visit_id": "V1",
                            "visit_revision": "visit-r1",
                            "position": 0,
                            "operation_class_id": "MILL",
                            "equipment_id": "M1",
                        }
                    ]
                )
            if "FROM core.equipment e" in query:
                return _Result(
                    [{"equipment_id": "M1", "core_revision": "equipment-r1"}]
                )
            if "FROM core.serialized_component c" in query:
                return _Result([])
            return super().execute(query, params)

    cfg = FacilityConfig(
        world_id="WORLD-1",
        equipment=(EquipmentSpec("M1", ("MILL",)),),
        routes=(RouteSpec("R1", "R1-r1", (VisitSpec("V1", "MILL", ("M1",), 2),)),),
        lots=(LotSpec("L1", "O1", "R1"),),
    )
    facility = OperationalFacility(cfg, provider=fifo())
    scenario = scenario_config(cfg, seed=19, horizon=10, scenario_id="S1")
    kernel_view = facility.physical_view(
        0, simulation_run_id="RUN-1", branch_id="PRIMARY"
    )
    checkpoint = ReplayCheckpointV1(
        scenario=asdict(scenario),
        seed=19,
        processed_events=0,
        event_sequence_digest="sha256:events-1",
        final_state_digest="sha256:state-1",
    )
    store = ProducerStore()

    digest = publish_physical_state_v1(store, kernel_view, checkpoint)

    assert len(digest) == 64
    assert store.statements[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"
    assert any(
        statement.startswith("INSERT INTO simulator.physical_state_snapshot")
        for statement in store.statements
    )


def _document_with_checkpoint(
    checkpoint_override: dict[str, Any],
) -> dict[str, Any]:
    cfg = FacilityConfig(
        world_id="WORLD-1",
        equipment=(EquipmentSpec("M1", ("MILL",)),),
        routes=(RouteSpec("R1", "R1-r1", (VisitSpec("V1", "MILL", ("M1",), 2),)),),
        lots=(LotSpec("L1", "O1", "R1"),),
    )
    view = OperationalFacility(cfg, provider=fifo()).physical_view(
        0, simulation_run_id="RUN-1", branch_id="PRIMARY"
    )
    checkpoint = ReplayCheckpointV1(
        scenario=checkpoint_override["scenario"],
        seed=19,
        processed_events=0,
        event_sequence_digest="sha256:events-1",
        final_state_digest="sha256:state-1",
    )
    return physical_state_document_v1(
        view,
        checkpoint,
        CoreFacilityBindingsV1(
            world_id="WORLD-1",
            simulation_run_id="RUN-1",
            branch_id="PRIMARY",
            lots=(CoreLotBindingV1("L1", "lot-r1", "O1", "order-r1", "R1", (), ()),),
            routes=(
                CoreRouteBindingV1(
                    "R1",
                    "R1-r1",
                    (CoreVisitBindingV1("V1", "visit-r1", 0, "MILL", "M1"),),
                ),
            ),
            equipment=(CoreEquipmentBindingV1("M1", "equipment-r1"),),
            components=(),
        ),
        captured_at=datetime(2026, 12, 17, tzinfo=UTC),
    )


def test_capture_core_facility_bindings_respects_explicit_exclude_lot_ids() -> None:
    seen_params: list[tuple[Any, ...]] = []

    class FilteredStore(_Store):
        def execute(self, query: str, params: tuple[Any, ...] = ()) -> _Result:
            seen_params.append(params)
            if "WHERE NOT (l.id = ANY(%s))" in query:
                assert "h.status='ACTIVE'" in query
                assert params == (["SIM-HISTORY-LOT-001"],)
                return _Result(
                    [
                        {
                            "lot_id": "L1",
                            "core_revision": "lot-r1",
                            "order_id": "O1",
                            "order_revision": "order-r1",
                            "route_id": "R1",
                            "active_hold_ids": [],
                        }
                    ]
                )
            if (
                "AND NOT (l.id = ANY(%s))" in query
                and "core.manufacturing_route" in query
            ):
                return _Result(
                    [
                        {
                            "route_id": "R1",
                            "route_revision": "R1-r1",
                            "visit_id": "V1",
                            "visit_revision": "visit-r1",
                            "position": 0,
                            "operation_class_id": "MILL",
                            "equipment_id": "M1",
                        }
                    ]
                )
            if "AND NOT (l.id = ANY(%s))" in query and "core.equipment" in query:
                return _Result(
                    [{"equipment_id": "M1", "core_revision": "equipment-r1"}]
                )
            if "WHERE NOT (c.lot_id = ANY(%s))" in query:
                return _Result([])
            return super().execute(query, params)

    bindings = capture_core_facility_bindings_v1(
        FilteredStore(),
        world_id="WORLD-1",
        simulation_run_id="RUN-1",
        branch_id="PRIMARY",
        exclude_lot_ids=("SIM-HISTORY-LOT-001",),
    )
    assert [lot.lot_id for lot in bindings.lots] == ["L1"]
    assert all(p == (["SIM-HISTORY-LOT-001"],) for p in seen_params)


def test_capture_core_facility_bindings_rejects_blank_excluded_lot_id() -> None:
    with pytest.raises(PhysicalStateStoreError, match="CORE_BINDING_FILTER_INVALID"):
        capture_core_facility_bindings_v1(
            _Store(),
            world_id="WORLD-1",
            simulation_run_id="RUN-1",
            branch_id="PRIMARY",
            exclude_lot_ids=(" ",),
        )
