"""Core-owned canonical identities for the isolated synthetic history scenario.

These rows are deterministic bootstrap data for the local Compose research
scenario. They are not production records and do not contain labels or Oracle
data. The Simulator may reference them only after the authenticated Core
identity snapshot returns the same IDs and revisions. The general demo bootstrap
leaves these rows disabled by default; the isolated history scenario opts in
with ``CAP_ENABLE_SYNTHETIC_HISTORY_SEED=1``. Other flag values fail closed.
"""

from __future__ import annotations

import os
from typing import Protocol, TypeVar

from manufacturing_core.domain import (
    Entity,
    Equipment,
    Lot,
    ManufacturingRoute,
    ProductFamily,
    ProductionOrderWithFamily,
    RouteVisit,
    SerializedComponent,
)

EntityModel = TypeVar("EntityModel", bound=Entity)


class CoreIdentityRepository(Protocol):
    def get(self, model: type[EntityModel], identity: str) -> EntityModel | None: ...

    def insert(self, entity: Entity) -> None: ...


class HistoryIdentityConflict(RuntimeError):
    """A deterministic synthetic identity already exists with other facts."""


HISTORY_FAMILY_ID = "SIM-HISTORY-FAMILY-001"
HISTORY_ORDER_ID = "SIM-HISTORY-ORDER-001"
HISTORY_ROUTE_ID = "SIM-HISTORY-ROUTE-001"
HISTORY_LOT_ID = "SIM-HISTORY-LOT-001"
HISTORY_EQUIPMENT_ID = "SIM-HISTORY-CNC-001"
HISTORY_VISIT_ID = "SIM-HISTORY-VISIT-001"
HISTORY_COMPONENT_IDS = (
    "SIM-HISTORY-COMPONENT-001",
    "SIM-HISTORY-COMPONENT-002",
)
HISTORY_SEED_ENV = "CAP_ENABLE_SYNTHETIC_HISTORY_SEED"


def synthetic_history_seed_enabled(value: str | None = None) -> bool:
    """Enable history identities only for an explicitly selected demo scenario."""
    selected = os.environ.get(HISTORY_SEED_ENV, "0") if value is None else value
    if selected not in {"0", "1"}:
        raise ValueError(f"{HISTORY_SEED_ENV} must be exactly 0 or 1")
    return selected == "1"


def ensure_history_identity_seed_if_enabled(
    repository: CoreIdentityRepository, value: str | None = None
) -> bool:
    """Seed only when the isolated synthetic-history scenario opts in."""
    if not synthetic_history_seed_enabled(value):
        return False
    ensure_history_identity_seed(repository)
    return True


def history_identity_entities() -> tuple[Entity, ...]:
    """Return the immutable Core-owned entity closure for the synthetic run."""
    return (
        ProductFamily(id=HISTORY_FAMILY_ID, revision="family-r1"),
        Equipment(id=HISTORY_EQUIPMENT_ID, revision="equipment-r1"),
        ManufacturingRoute(
            id=HISTORY_ROUTE_ID,
            revision="route-r1",
            visits=(
                RouteVisit(
                    id=HISTORY_VISIT_ID,
                    revision="visit-r1",
                    route_id=HISTORY_ROUTE_ID,
                    operation_class_id="ROUGH-MACHINING",
                    equipment_id=HISTORY_EQUIPMENT_ID,
                ),
            ),
        ),
        ProductionOrderWithFamily(
            id=HISTORY_ORDER_ID,
            revision="order-r1",
            route_id=HISTORY_ROUTE_ID,
            product_family_id=HISTORY_FAMILY_ID,
        ),
        Lot(
            id=HISTORY_LOT_ID,
            revision="lot-r1",
            order_id=HISTORY_ORDER_ID,
        ),
        *(
            SerializedComponent(
                id=identity,
                revision="component-r1",
                lot_id=HISTORY_LOT_ID,
            )
            for identity in HISTORY_COMPONENT_IDS
        ),
    )


def ensure_history_identity_seed(repository: CoreIdentityRepository) -> None:
    """Insert the canonical demo identity closure without updating existing rows."""
    for expected in history_identity_entities():
        current = repository.get(type(expected), expected.id)
        if current is None:
            repository.insert(expected)
        elif current != expected:
            raise HistoryIdentityConflict(
                f"synthetic Core identity conflicts: {type(expected).__name__}"
            )
