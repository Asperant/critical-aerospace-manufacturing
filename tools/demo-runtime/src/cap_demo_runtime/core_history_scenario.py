"""Build an immutable Simulator scenario from an authenticated Core snapshot."""

from __future__ import annotations

from manufacturing_core.identity_snapshot_v1 import SimulatorIdentitySnapshotV1
from manufacturing_simulator.clock import TimeUnit
from manufacturing_simulator.operations import (
    EquipmentSpec,
    FacilityConfig,
    LotSpec,
    RouteSpec,
    VisitSpec,
)
from manufacturing_simulator.scenario_library import (
    ScenarioLibraryError,
    ScenarioVersion,
)

CORE_BOUND_HISTORY_SCENARIO_ID = "core-bound-history"
CORE_BOUND_HISTORY_SCENARIO_VERSION = "1.0.0"
CORE_BOUND_HISTORY_SIMULATOR_VERSION = "opsem-1"
CORE_BOUND_HISTORY_HORIZON = 600
CORE_BOUND_HISTORY_OPERATION_TICKS = 4


def scenario_from_core_snapshot(
    snapshot: SimulatorIdentitySnapshotV1,
) -> ScenarioVersion:
    """Use exact Core entity IDs to parameterize a deterministic synthetic run.

    Durations are versioned synthetic assumptions. Identities, routes, operations,
    and equipment capabilities come only from the canonical Core response.
    """
    if not isinstance(snapshot, SimulatorIdentitySnapshotV1):
        raise TypeError("an authenticated Core identity snapshot is required")
    if not snapshot.lots or not snapshot.route.visits:
        raise ScenarioLibraryError("Core route and lot identities are required")

    visits = tuple(
        VisitSpec(
            visit_id=visit.id,
            operation_class=visit.operation_class_id,
            eligible_equipment=(visit.equipment_id,),
            mean_duration=CORE_BOUND_HISTORY_OPERATION_TICKS,
        )
        for visit in snapshot.route.visits
    )
    route = RouteSpec(
        route_id=snapshot.route.id,
        revision=snapshot.route.revision,
        visits=visits,
    )
    operation_classes: dict[str, set[str]] = {}
    for visit in snapshot.route.visits:
        operation_classes.setdefault(visit.equipment_id, set()).add(
            visit.operation_class_id
        )
    equipment = tuple(
        EquipmentSpec(identity, tuple(sorted(classes)))
        for identity, classes in sorted(operation_classes.items())
    )
    lots = tuple(
        LotSpec(
            lot_id=lot.id,
            order_id=snapshot.order.id,
            route_id=snapshot.route.id,
            release_at=0,
            due_at=CORE_BOUND_HISTORY_HORIZON - 1,
        )
        for lot in snapshot.lots
    )
    facility = FacilityConfig(
        world_id=snapshot.world_id,
        equipment=equipment,
        routes=(route,),
        lots=lots,
    )
    return ScenarioVersion(
        scenario_id=CORE_BOUND_HISTORY_SCENARIO_ID,
        version=CORE_BOUND_HISTORY_SCENARIO_VERSION,
        family="core-bound-history",
        simulator_version=CORE_BOUND_HISTORY_SIMULATOR_VERSION,
        time_unit=TimeUnit.MICROSECOND,
        horizon=CORE_BOUND_HISTORY_HORIZON,
        facility=facility,
    )
