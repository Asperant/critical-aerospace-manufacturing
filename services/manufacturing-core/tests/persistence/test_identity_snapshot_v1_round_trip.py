"""Core ProductFamily identity snapshot over real PostgreSQL and runtime role."""

import pytest
from conftest import Database
from manufacturing_core.database import connect_runtime
from manufacturing_core.domain import (
    Equipment,
    Lot,
    ManufacturingRoute,
    ProductFamily,
    ProductionOrderWithFamily,
    RouteVisit,
    SerializedComponent,
)
from manufacturing_core.identity_snapshot_v1 import (
    SimulatorIdentitySnapshotRequestV1,
    query_simulator_identity_snapshot_v1,
)
from manufacturing_core.query_v1 import OrderQueryRequestV1, query_order_v1
from manufacturing_core.repository import CoreRepository
from psycopg.errors import ForeignKeyViolation

pytestmark = pytest.mark.integration


def test_core_family_identity_snapshot_round_trip(database: Database) -> None:
    with connect_runtime(database.runtime_dsn) as connection:
        repository = CoreRepository(connection)
        repository.insert(ProductFamily(id="TEST-FAMILY-1", revision="family-r1"))
        repository.insert(Equipment(id="TEST-CNC-1", revision="equipment-r1"))
        repository.insert(
            ManufacturingRoute(
                id="TEST-ROUTE-1",
                revision="route-r1",
                visits=(
                    RouteVisit(
                        id="TEST-VISIT-1",
                        revision="visit-r1",
                        route_id="TEST-ROUTE-1",
                        operation_class_id="MILL",
                        equipment_id="TEST-CNC-1",
                    ),
                ),
            )
        )
        repository.insert(
            ProductionOrderWithFamily(
                id="TEST-ORDER-1",
                revision="order-r1",
                route_id="TEST-ROUTE-1",
                product_family_id="TEST-FAMILY-1",
            )
        )
        repository.insert(
            Lot(id="TEST-LOT-1", revision="lot-r1", order_id="TEST-ORDER-1")
        )
        repository.insert(
            SerializedComponent(
                id="TEST-COMPONENT-1", revision="component-r1", lot_id="TEST-LOT-1"
            )
        )
        connection.commit()
        result = query_simulator_identity_snapshot_v1(
            repository,
            SimulatorIdentitySnapshotRequestV1(
                contract_version="core.simulator-identity-snapshot.v1",
                order_id="TEST-ORDER-1",
                world_id="TEST-SYNTHETIC-WORLD",
                simulation_run_id="TEST-RUN-1",
                branch_id="PRIMARY",
            ),
        )
        assert result.product_family == ProductFamily(
            id="TEST-FAMILY-1", revision="family-r1"
        )
        assert result.order.product_family_id == "TEST-FAMILY-1"
        assert result.components[0].id == "TEST-COMPONENT-1"
        assert result.route.visits[0].operation_class_id == "MILL"
        assert result.world_id == "TEST-SYNTHETIC-WORLD"
        assert result.branch_id == "PRIMARY"
        assert result.core_snapshot_digest.startswith("sha256:")
        isolation = connection.execute("SHOW transaction_isolation").fetchone()
        read_only = connection.execute("SHOW transaction_read_only").fetchone()
        assert isolation is not None
        assert read_only is not None
        assert isolation["transaction_isolation"] == "repeatable read"
        assert read_only["transaction_read_only"] == "on"

        # Existing v1 remains readable with its original order shape.
        legacy = query_order_v1(
            repository,
            OrderQueryRequestV1(
                contract_version="core.order-query.v1", order_id="TEST-ORDER-1"
            ),
        )
        assert legacy.order.model_dump() == {
            "id": "TEST-ORDER-1",
            "revision": "order-r1",
            "route_id": "TEST-ROUTE-1",
        }


def test_product_family_foreign_key_rejects_unknown_identity(
    database: Database,
) -> None:
    with (
        connect_runtime(database.runtime_dsn) as connection,
        pytest.raises(ForeignKeyViolation),
    ):
        CoreRepository(connection).insert(
            ProductionOrderWithFamily(
                id="TEST-ORDER-UNKNOWN-FAMILY",
                revision="order-r1",
                route_id="TEST-ROUTE-1",
                product_family_id="UNKNOWN-FAMILY",
            )
        )
