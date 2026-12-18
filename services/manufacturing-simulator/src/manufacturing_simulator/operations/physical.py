"""Read-only view of the physical facts the operational model owns (WP-SIM-003).

Only facts the model tracks are named here, so nothing else can leave through the
view: no health, wear, remaining work, completion time or random state. Facts the
model does not have (simulation run and branch identity, Core aggregate identity and
revision, a per-equipment revision) have no field; a consumer must not default them.
This is a local typed value for simulation output, not a published contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from manufacturing_simulator.decision import PROVENANCE
from manufacturing_simulator.operations.states import (
    EquipmentState,
    ExecutionState,
    LotLifecycle,
)


class MaintenanceActivity(StrEnum):
    """The service running on a machine. Qualification is an operational state."""

    NONE = "NONE"
    PLANNED = "PLANNED"
    CORRECTIVE = "CORRECTIVE"


@dataclass(frozen=True)
class RoutePosition:
    """Where a lot is. ``position`` is the 0-based index of the visit in its route."""

    route_id: str
    route_revision: str
    visit_id: str
    position: int
    operation_class: str


@dataclass(frozen=True)
class PhysicalLot:
    """One lot. ``local_revision`` is the Simulator's own, never a Core revision.

    ``(lot_id, rework_count, route_id, visit_id)`` names one pass over a visit.
    ``route_position`` is ``None`` unless the lot is in production.
    """

    lot_id: str
    order_id: str
    local_revision: str
    lifecycle: LotLifecycle
    execution_state: ExecutionState
    held: bool
    rework_count: int
    route_position: RoutePosition | None


@dataclass(frozen=True)
class PhysicalEquipment:
    """One machine. A lot paused by a failure stays assigned to it."""

    equipment_id: str
    operational_state: EquipmentState
    maintenance_activity: MaintenanceActivity
    assigned_lot_id: str | None


@dataclass(frozen=True)
class PhysicalFacilityView:
    """An immutable copy of one explicitly bound world's physical state.

    Run and branch are required transport context.  They are intentionally not
    inferred from the world or from a previous observation.
    """

    world_id: str
    simulation_run_id: str
    branch_id: str
    state_revision: str
    simulation_time: int
    lots: tuple[PhysicalLot, ...]
    equipment: tuple[PhysicalEquipment, ...]
    provenance: str = PROVENANCE
