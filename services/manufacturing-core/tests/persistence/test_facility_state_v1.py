"""The facility query reads a real, read-only repeatable PostgreSQL cut."""

import pytest
from conftest import Database
from manufacturing_core.database import connect_runtime
from manufacturing_core.domain import (
    Equipment,
    Lot,
    ManufacturingRoute,
    ProductionOrder,
    RouteVisit,
)
from manufacturing_core.facility_state_http_v1 import (
    FacilityStateQueryRequestV1,
    TrustedFacilityQueryContextV1,
    bind_core_facility_state_query_v1,
)
from manufacturing_core.facility_state_v1 import query_core_facility_state_v1
from manufacturing_core.repository import CoreRepository

pytestmark = pytest.mark.integration


def test_facility_query_reads_persisted_core_facts_and_keeps_simulator_unknown(
    database: Database,
) -> None:
    with connect_runtime(database.runtime_dsn) as connection, connection.transaction():
        repo = CoreRepository(connection)
        repo.insert(Equipment(id="FAC-E1", revision="equipment-r1"))
        repo.insert(
            ManufacturingRoute(
                id="FAC-R1",
                revision="route-r1",
                visits=(
                    RouteVisit(
                        id="FAC-V1",
                        revision="visit-r1",
                        route_id="FAC-R1",
                        operation_class_id="CNC",
                        equipment_id="FAC-E1",
                    ),
                ),
            )
        )
        repo.insert(
            ProductionOrder(id="FAC-O1", revision="order-r1", route_id="FAC-R1")
        )
        repo.insert(Lot(id="FAC-L1", revision="lot-r1", order_id="FAC-O1"))

    request = FacilityStateQueryRequestV1(
        contract_version="core.facility-state-query.v1",
        world_id="PRIMARY",
        simulation_run_id="RUN-1",
        branch_id="PRIMARY",
        as_of_mode="CURRENT",
        as_of=None,
    )
    trusted = TrustedFacilityQueryContextV1(
        service_identity="operations-bff",
        authorized_scopes=frozenset({"core:facility-state:read"}),
        delegated_actor=None,
        world_id="PRIMARY",
        simulation_run_id="RUN-1",
        branch_id="PRIMARY",
        as_of_mode="CURRENT",
        as_of=None,
        correlation_id="facility-query-test",
        causation_id=None,
        trace_id="facility-query-trace",
    )
    bound = bind_core_facility_state_query_v1(
        request, path_world_id="PRIMARY", trusted_context=trusted
    )
    with connect_runtime(database.runtime_dsn) as connection, connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        result = query_core_facility_state_v1(bound, connection)

    assert result.completeness["status"] == "PARTIAL"
    assert result.lots[0].lot_id == "FAC-L1"
    assert result.lots[0].lifecycle_state == "CREATED"
    assert result.lots[0].execution_state == "READY"
    assert result.lots[0].route_position is None
    assert result.equipment[0].equipment_id == "FAC-E1"
    assert result.equipment[0].equipment_state is None
    assert result.equipment[0].maintenance_state is None
