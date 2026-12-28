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
from collections.abc import Sequence
from dataclasses import dataclass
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


INDEPENDENT_HISTORY_COHORT_SEED_ENV = "CAP_ENABLE_INDEPENDENT_HISTORY_COHORT_SEED"
DEFAULT_INDEPENDENT_COHORT_COUNT = 10


@dataclass(frozen=True, slots=True)
class IndependentHistoryCohortSpec:
    """Canonical entity identities for one independent Core cohort."""

    cohort_index: int
    family_id: str
    equipment_id: str
    route_id: str
    visit_ids: tuple[str, ...]
    order_id: str
    lot_id: str
    component_ids: tuple[str, ...]
    operation_class_id: str = "ROUGH-MACHINING"

    @property
    def slug(self) -> str:
        return f"cohort-{self.cohort_index:02d}-{self.lot_id.lower()}"


def default_independent_history_cohorts(
    count: int = DEFAULT_INDEPENDENT_COHORT_COUNT,
) -> tuple[IndependentHistoryCohortSpec, ...]:
    """Return genuinely disjoint canonical Core cohorts for held-out M2 runs."""
    if count < 1:
        raise ValueError("cohort count must be positive")
    specs: list[IndependentHistoryCohortSpec] = []
    for idx in range(1, count + 1):
        prefix = f"SIM-HISTORY-COHORT-{idx:02d}"
        specs.append(
            IndependentHistoryCohortSpec(
                cohort_index=idx,
                family_id=f"{prefix}-FAMILY",
                equipment_id=f"{prefix}-CNC",
                route_id=f"{prefix}-ROUTE",
                visit_ids=(f"{prefix}-VISIT-01",),
                order_id=f"{prefix}-ORDER",
                lot_id=f"{prefix}-LOT",
                component_ids=(f"{prefix}-COMP-01", f"{prefix}-COMP-02"),
            )
        )
    return tuple(specs)


DEFAULT_INDEPENDENT_HISTORY_COHORTS = default_independent_history_cohorts()
HISTORY_ALL_LOT_IDS: tuple[str, ...] = (
    HISTORY_LOT_ID,
    *(spec.lot_id for spec in DEFAULT_INDEPENDENT_HISTORY_COHORTS),
)


def independent_history_cohort_seed_enabled(value: str | None = None) -> bool:
    """Enable multi-cohort independent Core history seeding only on explicit opt-in."""
    selected = (
        os.environ.get(INDEPENDENT_HISTORY_COHORT_SEED_ENV, "0")
        if value is None
        else value
    )
    if selected not in {"0", "1"}:
        raise ValueError(
            f"{INDEPENDENT_HISTORY_COHORT_SEED_ENV} must be exactly 0 or 1"
        )
    return selected == "1"


def independent_cohort_entities(
    specs: Sequence[IndependentHistoryCohortSpec] = DEFAULT_INDEPENDENT_HISTORY_COHORTS,
) -> tuple[Entity, ...]:
    """Build immutable disjoint Core entities across every cohort spec."""
    seen_families: set[str] = set()
    seen_equipment: set[str] = set()
    seen_routes: set[str] = set()
    seen_visits: set[str] = set()
    seen_orders: set[str] = set()
    seen_lots: set[str] = set()
    seen_components: set[str] = set()
    entities: list[Entity] = []
    for spec in specs:
        if spec.family_id in seen_families or spec.family_id == HISTORY_FAMILY_ID:
            raise HistoryIdentityConflict(
                f"duplicate cohort family_id {spec.family_id}"
            )
        if (
            spec.equipment_id in seen_equipment
            or spec.equipment_id == HISTORY_EQUIPMENT_ID
        ):
            raise HistoryIdentityConflict(
                f"duplicate cohort equipment_id {spec.equipment_id}"
            )
        if spec.route_id in seen_routes or spec.route_id == HISTORY_ROUTE_ID:
            raise HistoryIdentityConflict(f"duplicate cohort route_id {spec.route_id}")
        if spec.order_id in seen_orders or spec.order_id == HISTORY_ORDER_ID:
            raise HistoryIdentityConflict(f"duplicate cohort order_id {spec.order_id}")
        if spec.lot_id in seen_lots or spec.lot_id == HISTORY_LOT_ID:
            raise HistoryIdentityConflict(f"duplicate cohort lot_id {spec.lot_id}")
        seen_families.add(spec.family_id)
        seen_equipment.add(spec.equipment_id)
        seen_routes.add(spec.route_id)
        seen_orders.add(spec.order_id)
        seen_lots.add(spec.lot_id)

        visits: list[RouteVisit] = []
        for visit_id in spec.visit_ids:
            if visit_id in seen_visits or visit_id == HISTORY_VISIT_ID:
                raise HistoryIdentityConflict(f"duplicate cohort visit_id {visit_id}")
            seen_visits.add(visit_id)
            visits.append(
                RouteVisit(
                    id=visit_id,
                    revision=f"visit-cohort-{spec.cohort_index:02d}-r1",
                    route_id=spec.route_id,
                    operation_class_id=spec.operation_class_id,
                    equipment_id=spec.equipment_id,
                )
            )
        entities.extend(
            (
                ProductFamily(
                    id=spec.family_id,
                    revision=f"family-cohort-{spec.cohort_index:02d}-r1",
                ),
                Equipment(
                    id=spec.equipment_id,
                    revision=f"equipment-cohort-{spec.cohort_index:02d}-r1",
                ),
                ManufacturingRoute(
                    id=spec.route_id,
                    revision=f"route-cohort-{spec.cohort_index:02d}-r1",
                    visits=tuple(visits),
                ),
                ProductionOrderWithFamily(
                    id=spec.order_id,
                    revision=f"order-cohort-{spec.cohort_index:02d}-r1",
                    route_id=spec.route_id,
                    product_family_id=spec.family_id,
                ),
                Lot(
                    id=spec.lot_id,
                    revision=f"lot-cohort-{spec.cohort_index:02d}-r1",
                    order_id=spec.order_id,
                ),
            )
        )
        for comp_id in spec.component_ids:
            if comp_id in seen_components or comp_id in HISTORY_COMPONENT_IDS:
                raise HistoryIdentityConflict(
                    f"duplicate cohort component_id {comp_id}"
                )
            seen_components.add(comp_id)
            entities.append(
                SerializedComponent(
                    id=comp_id,
                    revision=f"component-cohort-{spec.cohort_index:02d}-r1",
                    lot_id=spec.lot_id,
                )
            )
    return tuple(entities)


def ensure_independent_history_cohort_seed(
    repository: CoreIdentityRepository,
    *,
    specs: Sequence[IndependentHistoryCohortSpec] = DEFAULT_INDEPENDENT_HISTORY_COHORTS,
) -> tuple[IndependentHistoryCohortSpec, ...]:
    """Insert all independent cohort entity closures idempotently through Core."""
    for expected in independent_cohort_entities(specs):
        current = repository.get(type(expected), expected.id)
        if current is None:
            repository.insert(expected)
        elif current != expected:
            raise HistoryIdentityConflict(
                f"synthetic cohort Core identity conflicts: {type(expected).__name__} {expected.id}"
            )
    return tuple(specs)


def ensure_independent_history_cohort_seed_if_enabled(
    repository: CoreIdentityRepository, value: str | None = None
) -> bool:
    """Seed multi-cohort independent Core identities only on explicit opt-in."""
    if not independent_history_cohort_seed_enabled(value):
        return False
    ensure_independent_history_cohort_seed(repository)
    return True


TARDINESS_COHORT_SEED_ENV = "CAP_ENABLE_M2_TARDINESS_COHORT_SEED"


@dataclass(frozen=True, slots=True)
class M2TardinessCohortSpec:
    """Immutable Core identity closure for a multi-lot M2 tardiness cohort."""

    cohort_index: int
    family_id: str
    equipment_id: str
    route_id: str
    visit_ids: tuple[str, ...]
    order_id: str
    lot_ids: tuple[str, ...]
    component_ids_by_lot: tuple[tuple[str, tuple[str, ...]], ...]
    operation_class_id: str = "ROUGH-MACHINING"

    @property
    def slug(self) -> str:
        return f"tardiness-cohort-{self.cohort_index:02d}"


def default_m2_tardiness_cohorts(
    count: int = 10, *, lots_per_order: int = 3
) -> tuple[M2TardinessCohortSpec, ...]:
    """Return disjoint multi-lot Core cohort definitions for M2 tardiness runs."""
    if count < 5:
        raise ValueError("at least 5 independent tardiness cohorts are required")
    if lots_per_order < 3:
        raise ValueError("each tardiness cohort requires at least 3 canonical lots")
    specs: list[M2TardinessCohortSpec] = []
    for idx in range(1, count + 1):
        prefix = f"SIM-TARDINESS-COHORT-{idx:02d}"
        lot_ids = tuple(
            f"{prefix}-LOT-{lot_i:02d}" for lot_i in range(1, lots_per_order + 1)
        )
        comp_map = tuple((lot_id, (f"{lot_id}-COMP-01",)) for lot_id in lot_ids)
        specs.append(
            M2TardinessCohortSpec(
                cohort_index=idx,
                family_id=f"{prefix}-FAMILY",
                equipment_id=f"{prefix}-CNC",
                route_id=f"{prefix}-ROUTE",
                visit_ids=(f"{prefix}-VISIT-01", f"{prefix}-VISIT-02"),
                order_id=f"{prefix}-ORDER",
                lot_ids=lot_ids,
                component_ids_by_lot=comp_map,
            )
        )
    return tuple(specs)


DEFAULT_M2_TARDINESS_COHORTS = default_m2_tardiness_cohorts()


def m2_tardiness_cohort_seed_enabled(value: str | None = None) -> bool:
    """Enable multi-lot M2 tardiness Core seeding only on explicit opt-in."""
    selected = (
        os.environ.get(TARDINESS_COHORT_SEED_ENV, "0") if value is None else value
    )
    if selected not in {"0", "1"}:
        raise ValueError(f"{TARDINESS_COHORT_SEED_ENV} must be exactly 0 or 1")
    return selected == "1"


def m2_tardiness_cohort_entities(
    specs: Sequence[M2TardinessCohortSpec] = DEFAULT_M2_TARDINESS_COHORTS,
) -> tuple[Entity, ...]:
    """Build immutable disjoint multi-lot Core entities for M2 tardiness cohorts."""
    seen_ids: set[str] = set()
    entities: list[Entity] = []
    for spec in specs:
        for identity in (
            spec.family_id,
            spec.equipment_id,
            spec.route_id,
            spec.order_id,
            *spec.visit_ids,
            *spec.lot_ids,
        ):
            if identity in seen_ids:
                raise HistoryIdentityConflict(
                    f"duplicate tardiness cohort identity {identity}"
                )
            seen_ids.add(identity)
        visits = tuple(
            RouteVisit(
                id=visit_id,
                revision=f"visit-tardiness-{spec.cohort_index:02d}-r1",
                route_id=spec.route_id,
                operation_class_id=spec.operation_class_id,
                equipment_id=spec.equipment_id,
            )
            for visit_id in spec.visit_ids
        )
        entities.extend(
            (
                ProductFamily(
                    id=spec.family_id,
                    revision=f"family-tardiness-{spec.cohort_index:02d}-r1",
                ),
                Equipment(
                    id=spec.equipment_id,
                    revision=f"equipment-tardiness-{spec.cohort_index:02d}-r1",
                ),
                ManufacturingRoute(
                    id=spec.route_id,
                    revision=f"route-tardiness-{spec.cohort_index:02d}-r1",
                    visits=visits,
                ),
                ProductionOrderWithFamily(
                    id=spec.order_id,
                    revision=f"order-tardiness-{spec.cohort_index:02d}-r1",
                    route_id=spec.route_id,
                    product_family_id=spec.family_id,
                ),
            )
        )
        for lot_id, comp_ids in spec.component_ids_by_lot:
            entities.append(
                Lot(
                    id=lot_id,
                    revision=f"lot-tardiness-{spec.cohort_index:02d}-r1",
                    order_id=spec.order_id,
                )
            )
            for comp_id in comp_ids:
                if comp_id in seen_ids:
                    raise HistoryIdentityConflict(f"duplicate component_id {comp_id}")
                seen_ids.add(comp_id)
                entities.append(
                    SerializedComponent(
                        id=comp_id,
                        revision=f"component-tardiness-{spec.cohort_index:02d}-r1",
                        lot_id=lot_id,
                    )
                )
    return tuple(entities)


def ensure_m2_tardiness_cohort_seed(
    repository: CoreIdentityRepository,
    *,
    specs: Sequence[M2TardinessCohortSpec] = DEFAULT_M2_TARDINESS_COHORTS,
) -> tuple[M2TardinessCohortSpec, ...]:
    """Insert all multi-lot M2 tardiness cohort closures idempotently through Core."""
    for expected in m2_tardiness_cohort_entities(specs):
        current = repository.get(type(expected), expected.id)
        if current is None:
            repository.insert(expected)
        elif current != expected:
            raise HistoryIdentityConflict(
                f"tardiness cohort Core identity conflicts: {type(expected).__name__} {expected.id}"
            )
    return tuple(specs)


def ensure_m2_tardiness_cohort_seed_if_enabled(
    repository: CoreIdentityRepository, value: str | None = None
) -> bool:
    """Seed multi-lot M2 tardiness Core identities only on explicit opt-in."""
    if not m2_tardiness_cohort_seed_enabled(value):
        return False
    ensure_m2_tardiness_cohort_seed(repository)
    return True
