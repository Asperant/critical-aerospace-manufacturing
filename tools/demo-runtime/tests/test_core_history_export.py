from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from cap_demo_runtime.core_history_export import (
    export_core_bound_component_history,
    export_core_bound_history,
    export_history_with_core_snapshots,
)
from cap_demo_runtime.core_history_scenario import (
    CORE_BOUND_COMPONENT_HISTORY_SCENARIO_ID,
    CORE_BOUND_HISTORY_SCENARIO_ID,
    CORE_BOUND_HISTORY_SCENARIO_VERSION,
    component_history_scenario_from_core_snapshot,
    scenario_from_core_snapshot,
)
from manufacturing_core.identity_snapshot_v1 import (
    SimulatorIdentitySnapshotRequestV1,
    SimulatorIdentitySnapshotV1,
)
from manufacturing_simulator.history_binding import simulation_run_id_for
from manufacturing_simulator.scenario_library import (
    SCENARIO_REGISTRY,
    SeedSet,
)

CONTRACT = (
    Path(__file__).resolve().parents[3]
    / "services/manufacturing-core/contracts/v1/simulator-identity-snapshot.contract-test.json"
)


class CoreQuery:
    def __init__(
        self, *, change_after_first: bool = False, no_components: bool = False
    ) -> None:
        self.requests: list[SimulatorIdentitySnapshotRequestV1] = []
        self.change_after_first = change_after_first
        self.no_components = no_components

    def query(
        self, request: SimulatorIdentitySnapshotRequestV1
    ) -> SimulatorIdentitySnapshotV1:
        self.requests.append(request)
        raw = json.loads(CONTRACT.read_text("utf-8"))
        raw.update(
            {
                "world_id": request.world_id,
                "simulation_run_id": request.simulation_run_id,
                "branch_id": request.branch_id,
            }
        )
        if self.no_components:
            raw["components"] = []
        if self.change_after_first and len(self.requests) > 1:
            raw["route"]["revision"] = "route-r2"
        content = {
            key: raw[key]
            for key in (
                "world_id",
                "simulation_run_id",
                "branch_id",
                "order",
                "product_family",
                "route",
                "lots",
                "components",
                "equipment",
            )
        }
        raw["core_snapshot_digest"] = (
            "sha256:"
            + hashlib.sha256(
                json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
        )
        return SimulatorIdentitySnapshotV1.model_validate(raw)


def test_history_queries_each_exact_run_and_keeps_nonmatching_identities_unbound() -> (
    None
):
    scenario = SCENARIO_REGISTRY.get("synthetic-nominal", "1.0.0")
    seed_set = SeedSet("single-development", "1.0.0", (7,))
    query = CoreQuery()

    bundle = export_history_with_core_snapshots(
        scenario,
        seed_set,
        core_order_id="TEST-ORDER-1",
        branch_id="PRIMARY",
        source=query,
    )

    assert query.requests == [
        SimulatorIdentitySnapshotRequestV1(
            contract_version="core.simulator-identity-snapshot.v1",
            order_id="TEST-ORDER-1",
            world_id=scenario.facility.world_id,
            simulation_run_id=simulation_run_id_for(
                scenario, seed_set, seed=7, branch_id="PRIMARY"
            ),
            branch_id="PRIMARY",
        )
    ]
    assert bundle["schema_version"] == "simulator.operational-history-export.v3"
    assert bundle["core_binding_status"] == "UNBOUND"
    assert all(
        record["canonical_references"]["binding_status"] == "UNBOUND"
        for record in bundle["records"]
    )
    assert bundle["oracle_data_included"] is False


def test_missing_canonical_order_is_not_replaced_with_a_generated_identity() -> None:
    scenario = SCENARIO_REGISTRY.get("synthetic-nominal", "1.0.0")
    seed_set = SeedSet("single-development", "1.0.0", (7,))

    with pytest.raises(ValueError, match="core_order_id is required"):
        export_history_with_core_snapshots(
            scenario,
            seed_set,
            core_order_id=" ",
            branch_id="PRIMARY",
            source=CoreQuery(),
        )


def test_core_bound_scenario_uses_exact_snapshot_ids_and_final_run_context() -> None:
    seed_set = SeedSet("single-development", "1.0.0", (7,))
    query = CoreQuery()

    bundle = export_core_bound_history(
        seed_set,
        core_order_id="TEST-ORDER-1",
        world_id="TEST-WORLD",
        branch_id="PRIMARY",
        source=query,
    )

    assert query.requests[0].simulation_run_id == "core-history-input-snapshot-v1"
    final_request = query.requests[1]
    assert final_request.world_id == "TEST-WORLD"
    assert final_request.branch_id == "PRIMARY"
    assert final_request.simulation_run_id == bundle["runs"][0]["simulation_run_id"]
    assert bundle["scenario"]["scenario_id"] == CORE_BOUND_HISTORY_SCENARIO_ID
    assert bundle["scenario"]["scenario_version"] == CORE_BOUND_HISTORY_SCENARIO_VERSION
    assert bundle["oracle_data_included"] is False

    lot_records = [
        record
        for record in bundle["records"]
        if "machine_id" in record["event"]["attributes"]
    ]
    assert lot_records
    for record in lot_records:
        refs = record["canonical_references"]
        assert refs["product_family"] == {
            "id": "TEST-FAMILY-1",
            "revision": "family-r1",
        }
        assert refs["route"] == {"id": "TEST-ROUTE-1", "revision": "route-r1"}
        assert refs["lot"] == {"id": "TEST-LOT-1", "revision": "lot-r1"}
        assert refs["operation"] == {"id": "TEST-VISIT-1", "revision": "visit-r1"}
        assert refs["resource"] == {"id": "TEST-CNC-1", "revision": "equipment-r1"}
        # Lot-level events do not acquire component identity by inference.
        assert refs["serialized_component"] is None


def test_core_bound_scenario_refuses_core_revision_change_before_export() -> None:
    query = CoreQuery(change_after_first=True)

    with pytest.raises(ValueError, match="identity facts changed"):
        export_core_bound_history(
            SeedSet("single-development", "1.0.0", (7,)),
            core_order_id="TEST-ORDER-1",
            world_id="TEST-WORLD",
            branch_id="PRIMARY",
            source=query,
        )

    assert len(query.requests) == 2


def test_component_history_uses_exact_core_component_bindings_and_revision() -> None:
    seed_set = SeedSet("single-development", "1.0.0", (7,))
    query = CoreQuery()

    bundle = export_core_bound_component_history(
        seed_set,
        core_order_id="TEST-ORDER-1",
        world_id="TEST-WORLD",
        branch_id="PRIMARY",
        source=query,
    )

    assert (
        query.requests[0].simulation_run_id
        == "core-component-history-input-snapshot-v1"
    )
    assert query.requests[1].simulation_run_id == bundle["runs"][0]["simulation_run_id"]
    assert bundle["scenario"]["scenario_id"] == CORE_BOUND_COMPONENT_HISTORY_SCENARIO_ID
    component_ops = [
        record
        for record in bundle["records"]
        if record["event"]["kind"] == "PROCESS_COMPLETED"
    ]
    assert component_ops
    for record in component_ops:
        refs = record["canonical_references"]
        assert refs["binding_status"] == "BOUND"
        assert refs["serialized_component"] == {
            "id": "TEST-COMPONENT-1",
            "revision": "component-r1",
        }
        assert (
            record["event"]["attributes"]["serialized_component_id"]
            == "TEST-COMPONENT-1"
        )
        assert record["world_id"] == "TEST-WORLD"
        assert record["branch_id"] == "PRIMARY"
        assert record["simulation_time"]["unit"] == "us"
    assert all("VISION" not in record["event"]["kind"] for record in bundle["records"])
    assert bundle["oracle_data_included"] is False


def test_component_history_requires_core_components_and_keeps_old_scenario_digest() -> (
    None
):
    query = CoreQuery(no_components=True)
    with pytest.raises(ValueError, match="canonical Core serialized components"):
        export_core_bound_component_history(
            SeedSet("single-development", "1.0.0", (7,)),
            core_order_id="TEST-ORDER-1",
            world_id="TEST-WORLD",
            branch_id="PRIMARY",
            source=query,
        )

    raw = json.loads(CONTRACT.read_text("utf-8"))
    snapshot = SimulatorIdentitySnapshotV1.model_validate(raw)
    old_scenario = scenario_from_core_snapshot(snapshot)
    new_scenario = component_history_scenario_from_core_snapshot(snapshot)
    assert old_scenario.config_sha256 == old_scenario.facility.digest()
    assert new_scenario.config_sha256 != old_scenario.config_sha256
    assert new_scenario.family == "component-follows-canonical-lot-route-v1"
    assert new_scenario.component_bindings == (("TEST-LOT-1", ("TEST-COMPONENT-1",)),)


def test_component_history_fails_if_core_identity_revisions_change_between_queries() -> (
    None
):
    with pytest.raises(ValueError, match="identity facts changed"):
        export_core_bound_component_history(
            SeedSet("single-development", "1.0.0", (7,)),
            core_order_id="TEST-ORDER-1",
            world_id="TEST-WORLD",
            branch_id="PRIMARY",
            source=CoreQuery(change_after_first=True),
        )


def test_component_history_marks_runs_and_bundle_bound_when_all_events_match_core() -> (
    None
):
    seed_set = SeedSet("operational-development", "1.0.0", (7, 19, 43, 101))
    bundle = export_core_bound_component_history(
        seed_set,
        core_order_id="TEST-ORDER-1",
        world_id="TEST-WORLD",
        branch_id="PRIMARY",
        source=CoreQuery(),
    )

    assert bundle["core_binding_status"] == "BOUND"
    assert [run["seed"] for run in bundle["runs"]] == [7, 19, 43, 101]
    assert all(run["canonical_binding_status"] == "BOUND" for run in bundle["runs"])
    lot_level = [
        record
        for record in bundle["records"]
        if record["event"]["kind"] != "PROCESS_COMPLETED"
    ]
    assert lot_level
    assert all(
        record["canonical_references"]["binding_status"] == "UNBOUND"
        and record["canonical_references"]["lot"]["id"] == "TEST-LOT-1"
        and record["canonical_references"]["product_family"]["id"] == "TEST-FAMILY-1"
        and record["canonical_references"]["route"]["id"] == "TEST-ROUTE-1"
        for record in lot_level
    )


def test_component_history_fails_closed_without_matching_snapshots() -> None:
    from manufacturing_simulator.history_binding import export_operational_history_v3

    query = CoreQuery()
    seed_set = SeedSet("single-development", "1.0.0", (7,))
    initial = query.query(
        SimulatorIdentitySnapshotRequestV1(
            contract_version="core.simulator-identity-snapshot.v1",
            order_id="TEST-ORDER-1",
            world_id="TEST-WORLD",
            simulation_run_id="probe",
            branch_id="PRIMARY",
        )
    )
    scenario = component_history_scenario_from_core_snapshot(initial)
    bundle = export_operational_history_v3(
        scenario, seed_set, branch_id="PRIMARY", core_snapshots=[]
    )
    assert bundle["core_binding_status"] == "UNBOUND"
    assert all(r["canonical_binding_status"] == "UNBOUND" for r in bundle["runs"])
