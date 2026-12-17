from __future__ import annotations

from cap_demo_runtime.demo_lab import _quality_simulator, _simulator_run


def test_demo_simulation_run_has_unique_primary_binding_and_binds_state() -> None:
    first = _simulator_run(
        world_id="DEMO-WORLD",
        seed=42,
        horizon=12,
        max_events=100,
        lot_count=2,
        defect_per_mille=0,
        failure_at=None,
    )
    second = _simulator_run(
        world_id="DEMO-WORLD",
        seed=42,
        horizon=12,
        max_events=100,
        lot_count=2,
        defect_per_mille=0,
        failure_at=None,
    )

    first_binding = first["simulation_context"]
    second_binding = second["simulation_context"]
    assert first_binding["world_id"] == "DEMO-WORLD"
    assert first_binding["branch_id"] == "PRIMARY"
    assert first_binding["simulation_run_id"] != second_binding["simulation_run_id"]
    assert (
        first["state"]["initial"]["simulation_run_id"]
        == first_binding["simulation_run_id"]
    )
    assert (
        first["state"]["final"]["simulation_run_id"]
        == first_binding["simulation_run_id"]
    )
    assert first["state"]["final"]["branch_id"] == "PRIMARY"
    final_view = first["state"]["final"]["physical_view"]
    assert final_view["world_id"] == first_binding["world_id"]
    assert final_view["simulation_run_id"] == first_binding["simulation_run_id"]
    assert final_view["branch_id"] == first_binding["branch_id"]


def test_quality_simulation_run_has_unique_primary_binding_and_event_ref() -> None:
    first = _quality_simulator("DEMO-WORLD", "DEMO-LOT-1", 42)
    second = _quality_simulator("DEMO-WORLD", "DEMO-LOT-1", 42)

    assert first["simulation_context"]["world_id"] == "DEMO-WORLD"
    assert first["simulation_context"]["branch_id"] == "PRIMARY"
    assert (
        first["simulation_context"]["simulation_run_id"]
        != second["simulation_context"]["simulation_run_id"]
    )
    assert first["event_ref"] != second["event_ref"]
    assert (
        first["physical_view"]["simulation_run_id"]
        == first["simulation_context"]["simulation_run_id"]
    )
    assert first["physical_view"]["branch_id"] == "PRIMARY"


def test_physical_snapshot_run_preserves_canonical_hold_and_route_position() -> None:
    current = _quality_simulator(
        "DEMO-WORLD",
        "DEMO-LOT-1",
        42,
        held=True,
        horizon=0,
        require_anomaly=False,
    )

    lot = current["physical_view"]["lots"][0]
    assert current["event_type"] is None
    assert current["simulation_context"]["branch_id"] == "PRIMARY"
    assert lot["held"] is True
    assert lot["route_position"] == {
        "route_id": "DEMO-ROUTE",
        "route_revision": "route-rev-1",
        "visit_id": "DEMO-VISIT-1",
        "position": 0,
        "operation_class": "ROUGH-MACHINING",
    }
