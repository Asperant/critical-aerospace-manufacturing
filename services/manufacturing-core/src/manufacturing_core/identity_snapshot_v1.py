"""Exact-context Core identity snapshot v1 for canonical ML history references."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from manufacturing_core.domain import (
    Equipment,
    Identity,
    Lot,
    ManufacturingRoute,
    ProductFamily,
    ProductionOrderWithFamily,
    SerializedComponent,
    validate_references,
)

if TYPE_CHECKING:
    from manufacturing_core.repository import CoreRepository

CONTRACT_VERSION: Final = "core.simulator-identity-snapshot.v1"
Digest = Annotated[
    str, StringConstraints(strict=True, pattern=r"^sha256:[0-9a-f]{64}$")
]


class SimulatorIdentitySnapshotRequestV1(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        json_schema_extra={
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "urn:cap:core:simulator-identity-snapshot-request:v1",
        },
    )

    contract_version: Literal["core.simulator-identity-snapshot.v1"]
    order_id: Identity
    world_id: Identity
    simulation_run_id: Identity
    branch_id: Identity


class SimulatorIdentitySnapshotV1(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        json_schema_extra={
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "urn:cap:core:simulator-identity-snapshot:v1",
        },
    )

    contract_version: Literal["core.simulator-identity-snapshot.v1"]
    world_id: Identity
    simulation_run_id: Identity
    branch_id: Identity
    core_snapshot_digest: Digest
    order: ProductionOrderWithFamily
    product_family: ProductFamily | None
    route: ManufacturingRoute
    lots: tuple[Lot, ...]
    components: tuple[SerializedComponent, ...]
    equipment: tuple[Equipment, ...]

    @model_validator(mode="after")
    def complete_references(self) -> Self:
        validate_references(
            orders=(self.order,),
            lots=self.lots,
            components=self.components,
            routes=(self.route,),
            equipment=self.equipment,
        )
        if self.order.product_family_id is None:
            if self.product_family is not None:
                raise ValueError("unbound ProductFamily must remain null")
        elif (
            self.product_family is None
            or self.product_family.id != self.order.product_family_id
        ):
            raise ValueError("ProductFamily reference does not match Core order")
        for entities in (self.lots, self.components, self.equipment):
            if tuple(item.id for item in entities) != tuple(
                sorted(item.id for item in entities)
            ):
                raise ValueError("entity collections must be ordered by identity")
        if {item.id for item in self.equipment} != {
            visit.equipment_id for visit in self.route.visits
        }:
            raise ValueError("equipment references must exactly match the route")
        if len(self.core_snapshot_digest) != len("sha256:") + 64 or not (
            self.core_snapshot_digest.startswith("sha256:")
            and all(
                character in "0123456789abcdef"
                for character in self.core_snapshot_digest[7:]
            )
        ):
            raise ValueError("core_snapshot_digest must be a SHA-256 content digest")
        content = {
            "world_id": self.world_id,
            "simulation_run_id": self.simulation_run_id,
            "branch_id": self.branch_id,
            "order": self.order.model_dump(mode="json"),
            "product_family": (
                None
                if self.product_family is None
                else self.product_family.model_dump(mode="json")
            ),
            "route": self.route.model_dump(mode="json"),
            "lots": [item.model_dump(mode="json") for item in self.lots],
            "components": [item.model_dump(mode="json") for item in self.components],
            "equipment": [item.model_dump(mode="json") for item in self.equipment],
        }
        expected_digest = (
            "sha256:"
            + hashlib.sha256(
                json.dumps(content, sort_keys=True, separators=(",", ":")).encode(
                    "utf-8"
                )
            ).hexdigest()
        )
        if self.core_snapshot_digest != expected_digest:
            raise ValueError("core_snapshot_digest does not match query content")
        return self


class QueryReferenceError(ValueError):
    """Typed query failure; codes have no implied HTTP mapping."""

    def __init__(
        self,
        code: Literal[
            "ORDER_NOT_FOUND",
            "MISSING_ROUTE",
            "MISSING_EQUIPMENT",
            "MISSING_PRODUCT_FAMILY",
        ],
    ) -> None:
        self.code = code
        super().__init__(code)


def query_simulator_identity_snapshot_v1(
    repository: CoreRepository, request: SimulatorIdentitySnapshotRequestV1
) -> SimulatorIdentitySnapshotV1:
    """Read current Core identities and echo the exact requested simulation context.

    The returned SHA-256 is a deterministic digest of this content. It does not
    certify world/run correspondence, database freshness or caller authority.
    """
    if not isinstance(request, SimulatorIdentitySnapshotRequestV1):
        raise TypeError("SimulatorIdentitySnapshotRequestV1 is required")
    repository.begin_consistent_read()
    order = repository.get(ProductionOrderWithFamily, request.order_id)
    if order is None:
        raise QueryReferenceError("ORDER_NOT_FOUND")
    route = repository.get(ManufacturingRoute, order.route_id)
    if route is None:
        raise QueryReferenceError("MISSING_ROUTE")
    family = (
        None
        if order.product_family_id is None
        else repository.get(ProductFamily, order.product_family_id)
    )
    if order.product_family_id is not None and family is None:
        raise QueryReferenceError("MISSING_PRODUCT_FAMILY")
    lots = tuple(sorted(repository.lots_for_order(order.id), key=lambda lot: lot.id))
    components = tuple(
        sorted(
            (
                component
                for lot in lots
                for component in repository.components_for_lot(lot.id)
            ),
            key=lambda component: component.id,
        )
    )
    equipment: list[Equipment] = []
    for identity in sorted({visit.equipment_id for visit in route.visits}):
        item = repository.get(Equipment, identity)
        if item is None:
            raise QueryReferenceError("MISSING_EQUIPMENT")
        equipment.append(item)
    content = {
        "world_id": request.world_id,
        "simulation_run_id": request.simulation_run_id,
        "branch_id": request.branch_id,
        "order": order.model_dump(mode="json"),
        "product_family": None if family is None else family.model_dump(mode="json"),
        "route": route.model_dump(mode="json"),
        "lots": [lot.model_dump(mode="json") for lot in lots],
        "components": [item.model_dump(mode="json") for item in components],
        "equipment": [item.model_dump(mode="json") for item in equipment],
    }
    digest = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(content, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    )
    return SimulatorIdentitySnapshotV1(
        contract_version=CONTRACT_VERSION,
        world_id=request.world_id,
        simulation_run_id=request.simulation_run_id,
        branch_id=request.branch_id,
        core_snapshot_digest=digest,
        order=order,
        product_family=family,
        route=route,
        lots=lots,
        components=components,
        equipment=tuple(equipment),
    )
