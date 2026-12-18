"""The read-only physical view of the operational model (WP-SIM-003; TEST-SIM-KERNEL)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, fields, replace
from itertools import groupby, pairwise
from typing import Any

import pytest
from manufacturing_simulator import (
    PROVENANCE,
    InvalidTimeError,
    Kernel,
    ListPublisher,
    ScenarioEngine,
    fifo,
    is_evaluator_field,
)
from manufacturing_simulator.kernel import StepOutcome
from manufacturing_simulator.operations import (
    KINDS,
    EquipmentSpec,
    FacilityConfig,
    FailureSpec,
    HoldSpec,
    MaintenanceSpec,
    OperationalFacility,
    PhysicalEquipment,
    PhysicalFacilityView,
    PhysicalLot,
    ReworkDirectiveSpec,
    RoutePosition,
    scenario_config,
)
from ops_fixtures import config


def observe(
    cfg: FacilityConfig, *, look: bool = True
) -> tuple[list[PhysicalFacilityView], OperationalFacility, ListPublisher]:
    """Step the kernel to the end, taking a view before and after every event."""
    publisher = ListPublisher()
    facility = OperationalFacility(cfg, provider=fifo(), publisher=publisher)
    scenario = scenario_config(cfg, seed=7, horizon=3000)
    world = ScenarioEngine(KINDS).initialize(scenario)
    kernel = Kernel(world, facility.handlers())
    views = (
        [
            facility.physical_view(
                0, simulation_run_id="TEST-RUN-001", branch_id="PRIMARY"
            )
        ]
        if look
        else []
    )
    while kernel.step().outcome is StepOutcome.EXECUTED:
        if look:
            views.append(
                facility.physical_view(
                    kernel.status().now,
                    simulation_run_id="TEST-RUN-001",
                    branch_id="PRIMARY",
                )
            )
    return views, facility, publisher


def machines(**changes: Any) -> tuple[EquipmentSpec, ...]:
    return (
        EquipmentSpec("M1", ("MILL",), **changes.get("m1", {})),
        EquipmentSpec("M2", ("MILL",)),
        EquipmentSpec("INS1", ("INSPECT",), **changes.get("ins", {})),
    )


def history(views: list[PhysicalFacilityView], name: str) -> list[tuple[str, str]]:
    """The (operational state, maintenance activity) changes of one machine."""
    seen = (
        (e.operational_state.value, e.maintenance_activity.value)
        for view in views
        for e in view.equipment
        if e.equipment_id == name
    )
    return [key for key, _ in groupby(seen)]


def test_versioned_scenario_config_preserves_consumer_version_and_seed() -> None:
    scenario = scenario_config(
        config(lots=1),
        seed=29,
        horizon=3000,
        scenario_id="failure-family",
        scenario_version="2.1.0",
    )

    assert scenario.scenario_id == "failure-family"
    assert scenario.scenario_version == "2.1.0"
    assert scenario.seed == 29


def test_failure_repair_and_qualification_keep_the_paused_lot_assigned() -> None:
    cfg = config(
        lots=1,
        equipment=machines(m1={"qualification": 4}),
        failures=(FailureSpec("M1", 5),),
    )
    views, _, _ = observe(cfg)
    assert history(views, "M1")[:5] == [
        ("AVAILABLE", "NONE"),
        ("BUSY", "NONE"),
        ("MAINTENANCE", "CORRECTIVE"),
        ("QUALIFICATION", "NONE"),
        ("BUSY", "NONE"),
    ]
    down = [
        e
        for view in views
        for e in view.equipment
        if e.operational_state in {"MAINTENANCE", "QUALIFICATION"}
    ]
    assert down and {e.assigned_lot_id for e in down} == {"L1"}


def test_planned_maintenance_is_reported_only_while_it_runs() -> None:
    cfg = config(
        lots=1,
        maintenance=(MaintenanceSpec("M1", 3, 10), MaintenanceSpec("M2", 0, 10)),
    )
    views, _, _ = observe(cfg)
    assert history(views, "M2")[:3] == [
        ("AVAILABLE", "NONE"),
        ("MAINTENANCE", "PLANNED"),
        ("AVAILABLE", "NONE"),
    ]
    # M1 is busy when its window opens: nothing claims maintenance until the job ends.
    assert history(views, "M1")[:3] == [
        ("AVAILABLE", "NONE"),
        ("BUSY", "NONE"),
        ("MAINTENANCE", "PLANNED"),
    ]


def test_rework_and_reentrant_visits_have_distinct_route_positions() -> None:
    cfg = config(
        lots=1,
        failures=(FailureSpec("INS1", 1),),
        equipment=machines(ins={"mttr": 300}),
        reworks=(ReworkDirectiveSpec("D1", "L1", 100, "V1", "V1", "RW"),),
    )
    views, _, _ = observe(cfg)
    passes = [
        (lot.rework_count, p.route_id, p.visit_id, p.position)
        for view in views
        for lot in view.lots
        if (p := lot.route_position) is not None
    ]
    assert [key for key, _ in groupby(passes)] == [
        (0, "R1", "V1", 0),
        (0, "R1", "V2", 1),
        (1, "RW", "W1", 0),
        (1, "R1", "V1", 0),
        (1, "R1", "V2", 1),
        (1, "R1", "V3", 2),
    ]
    first, last = views[0].lots[0], views[-1].lots[0]
    assert (first.lifecycle, first.route_position) == ("CREATED", None)
    assert (last.lifecycle, last.route_position) == ("COMPLETED", None)
    position = next(
        lot.route_position for view in views for lot in view.lots if lot.route_position
    )
    assert position == RoutePosition("R1", "R1-rev1", "V1", 0, "MILL")


def test_every_change_of_physical_facts_moves_the_state_revision() -> None:
    cfg = config(
        lots=3,
        equipment=machines(m1={"qualification": 4, "degrade_after": 1}),
        failures=(FailureSpec("M1", 5), FailureSpec("INS1", 40)),
        maintenance=(MaintenanceSpec("M2", 3, 10),),
        holds=(HoldSpec("L3", 0, 60),),
        reworks=(ReworkDirectiveSpec("D1", "L1", 70, "V1", "V1", "RW"),),
    )
    views, _, _ = observe(cfg)
    assert any(lot.held for view in views for lot in view.lots)
    for old, new in pairwise(views):
        if (old.lots, old.equipment) != (new.lots, new.equipment):
            assert old.state_revision != new.state_revision
    for view in views:
        assert [lot.lot_id for lot in view.lots] == ["L1", "L2", "L3"]
        assert [e.equipment_id for e in view.equipment] == ["INS1", "M1", "M2"]
        assert view.provenance == PROVENANCE


def test_looking_changes_nothing_and_replays_identically_per_world() -> None:
    cfg = config(lots=3, failures=(FailureSpec("M1", 5),))
    views, watched, published = observe(cfg)
    again, _, _ = observe(cfg)
    _, unwatched, unwatched_events = observe(cfg, look=False)
    assert views == again
    assert watched.state_revision == unwatched.state_revision
    assert watched.lot_reports() == unwatched.lot_reports()
    assert published.events == unwatched_events.events
    other, _, _ = observe(replace(cfg, world_id="world-other"))
    assert {view.world_id for view in other} == {"world-other"}
    assert [replace(view, world_id=cfg.world_id) for view in other] == views
    with pytest.raises(FrozenInstanceError):
        views[-1].lots[0].held = True  # pyright: ignore[reportAttributeAccessIssue]


def test_the_view_names_only_modelled_operational_facts() -> None:
    names = {
        cls: [f.name for f in fields(cls)]
        for cls in (PhysicalFacilityView, PhysicalLot, PhysicalEquipment, RoutePosition)
    }
    assert names == {
        PhysicalFacilityView: [
            "world_id",
            "simulation_run_id",
            "branch_id",
            "state_revision",
            "simulation_time",
            "lots",
            "equipment",
            "provenance",
        ],
        PhysicalLot: [
            "lot_id",
            "order_id",
            "local_revision",
            "lifecycle",
            "execution_state",
            "held",
            "rework_count",
            "route_position",
        ],
        PhysicalEquipment: [
            "equipment_id",
            "operational_state",
            "maintenance_activity",
            "assigned_lot_id",
        ],
        RoutePosition: [
            "route_id",
            "route_revision",
            "visit_id",
            "position",
            "operation_class",
        ],
    }
    assert not any(is_evaluator_field(n) for group in names.values() for n in group)


@pytest.mark.parametrize("now", [-1, 1.5, True, "0", None])
def test_a_malformed_time_is_refused(now: Any) -> None:
    facility = OperationalFacility(config(lots=1))
    with pytest.raises(InvalidTimeError):
        facility.physical_view(
            now, simulation_run_id="TEST-RUN-001", branch_id="PRIMARY"
        )


@pytest.mark.parametrize(("run_id", "branch_id"), [(" ", "PRIMARY"), ("RUN-1", " ")])
def test_physical_view_requires_explicit_nonblank_run_and_branch(
    run_id: str, branch_id: str
) -> None:
    facility = OperationalFacility(config(lots=1))
    with pytest.raises(ValueError):
        facility.physical_view(0, simulation_run_id=run_id, branch_id=branch_id)
