"""Build an immutable Simulator scenario from an authenticated Core snapshot."""

from __future__ import annotations

from dataclasses import replace

from manufacturing_core.identity_snapshot_v1 import SimulatorIdentitySnapshotV1
from manufacturing_simulator.clock import TimeUnit
from manufacturing_simulator.history_binding import M2_TARDINESS_COHORT_FAMILY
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
CORE_BOUND_COMPONENT_HISTORY_SCENARIO_ID = "core-bound-component-history"
CORE_BOUND_COMPONENT_HISTORY_SCENARIO_VERSION = "1.0.0"
CORE_BOUND_HISTORY_SIMULATOR_VERSION = "opsem-1"
CORE_BOUND_HISTORY_HORIZON = 600
CORE_BOUND_HISTORY_OPERATION_TICKS = 4
CORE_BOUND_M2_TARDINESS_SCENARIO_ID = "core-bound-m2-tardiness-cohort"
CORE_BOUND_M2_TARDINESS_SCENARIO_VERSION = "1.0.0"
CORE_BOUND_M2_TARDINESS_MIN_LOTS = 3
CORE_BOUND_M2_TARDINESS_TIGHT_LOTS = 2
# Healthy-equipment bounds of opsem-1 processing time around the modeled mean.
_MIN_VISIT_TICKS = CORE_BOUND_HISTORY_OPERATION_TICKS * 3 // 4
_MAX_VISIT_TICKS = CORE_BOUND_HISTORY_OPERATION_TICKS * 5 // 4


def scenario_from_core_snapshot(
    snapshot: SimulatorIdentitySnapshotV1,
) -> ScenarioVersion:
    """Use exact Core entity IDs to parameterize a deterministic synthetic run.

    Durations are versioned synthetic assumptions. Identities, routes, operations,
    and equipment capabilities come only from the canonical Core response.
    """
    return _scenario_from_core_snapshot(
        snapshot,
        scenario_id=CORE_BOUND_HISTORY_SCENARIO_ID,
        version=CORE_BOUND_HISTORY_SCENARIO_VERSION,
        component_history=False,
    )


def component_history_scenario_from_core_snapshot(
    snapshot: SimulatorIdentitySnapshotV1,
) -> ScenarioVersion:
    """Build a distinct scenario with explicit Core component-to-lot bindings."""
    return _scenario_from_core_snapshot(
        snapshot,
        scenario_id=CORE_BOUND_COMPONENT_HISTORY_SCENARIO_ID,
        version=CORE_BOUND_COMPONENT_HISTORY_SCENARIO_VERSION,
        component_history=True,
    )


def m2_tardiness_cohort_scenario_from_core_snapshot(
    snapshot: SimulatorIdentitySnapshotV1,
) -> ScenarioVersion:
    """Build the opt-in multi-lot scenario with configured synthetic deadlines.

    All lots release at tick zero on the one Core route. The first two lot IDs get
    the minimum route processing time as their deadline, so the second of them to
    reach the shared equipment cannot meet it. Every other lot gets the worst-case
    time to process all lots one after another. Deadlines are scenario inputs, not
    outcomes or labels.
    """
    base = _scenario_from_core_snapshot(
        snapshot,
        scenario_id=CORE_BOUND_M2_TARDINESS_SCENARIO_ID,
        version=CORE_BOUND_M2_TARDINESS_SCENARIO_VERSION,
        component_history=True,
    )
    lots = sorted(base.facility.lots, key=lambda lot: lot.lot_id)
    if len(lots) < CORE_BOUND_M2_TARDINESS_MIN_LOTS:
        raise ScenarioLibraryError(
            f"tardiness cohort requires at least {CORE_BOUND_M2_TARDINESS_MIN_LOTS} "
            f"canonical lots; Core order {snapshot.order.id} has {len(lots)}"
        )
    if len(base.component_bindings) != len(lots):
        raise ScenarioLibraryError(
            "tardiness cohort requires canonical serialized components in every lot; "
            f"Core order {snapshot.order.id} does not provide them"
        )
    visit_count = len(snapshot.route.visits)
    tight_due_at = visit_count * _MIN_VISIT_TICKS
    slack_due_at = len(lots) * visit_count * _MAX_VISIT_TICKS
    facility = replace(
        base.facility,
        lots=tuple(
            replace(
                lot,
                due_at=(
                    tight_due_at
                    if index < CORE_BOUND_M2_TARDINESS_TIGHT_LOTS
                    else slack_due_at
                ),
            )
            for index, lot in enumerate(lots)
        ),
    )
    return replace(
        base,
        family=M2_TARDINESS_COHORT_FAMILY,
        horizon=max(CORE_BOUND_HISTORY_HORIZON, slack_due_at + 1),
        facility=facility,
    )


def _scenario_from_core_snapshot(
    snapshot: SimulatorIdentitySnapshotV1,
    *,
    scenario_id: str,
    version: str,
    component_history: bool,
) -> ScenarioVersion:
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
    component_bindings: tuple[tuple[str, tuple[str, ...]], ...] = ()
    if component_history:
        components_by_lot: dict[str, list[str]] = {lot.id: [] for lot in snapshot.lots}
        for component in snapshot.components:
            if component.lot_id not in components_by_lot:
                raise ScenarioLibraryError(
                    "Core component references a lot outside the requested identity closure"
                )
            components_by_lot[component.lot_id].append(component.id)
        if not any(components_by_lot.values()):
            raise ScenarioLibraryError(
                "canonical Core serialized components are required"
            )
        component_bindings = tuple(
            (lot_id, tuple(sorted(component_ids)))
            for lot_id, component_ids in sorted(components_by_lot.items())
            if component_ids
        )
    facility = FacilityConfig(
        world_id=snapshot.world_id,
        equipment=equipment,
        routes=(route,),
        lots=lots,
    )
    return ScenarioVersion(
        scenario_id=scenario_id,
        version=version,
        family=(
            "component-follows-canonical-lot-route-v1"
            if component_history
            else "core-bound-history"
        ),
        simulator_version=CORE_BOUND_HISTORY_SIMULATOR_VERSION,
        time_unit=TimeUnit.MICROSECOND,
        horizon=CORE_BOUND_HISTORY_HORIZON,
        facility=facility,
        component_bindings=component_bindings,
    )
