"""Exact-context canonical identity snapshot contract v1."""

import json
from pathlib import Path
from typing import cast

import pytest
from jsonschema import Draft202012Validator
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
    QueryReferenceError,
    SimulatorIdentitySnapshotRequestV1,
    SimulatorIdentitySnapshotV1,
    query_simulator_identity_snapshot_v1,
)
from manufacturing_core.repository import CoreRepository
from pydantic import ValidationError

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts" / "v1"


class Repository:
    def __init__(self, *, with_family: bool = True) -> None:
        self.values = {
            (ProductionOrderWithFamily, "ORDER-1"): ProductionOrderWithFamily(
                id="ORDER-1",
                revision="order-r1",
                route_id="ROUTE-1",
                product_family_id="FAMILY-1" if with_family else None,
            ),
            (ProductFamily, "FAMILY-1"): ProductFamily(
                id="FAMILY-1", revision="family-r1"
            ),
            (ManufacturingRoute, "ROUTE-1"): ManufacturingRoute(
                id="ROUTE-1",
                revision="route-r1",
                visits=(
                    RouteVisit(
                        id="VISIT-1",
                        revision="visit-r1",
                        route_id="ROUTE-1",
                        operation_class_id="MILL",
                        equipment_id="CNC-1",
                    ),
                ),
            ),
            (Equipment, "CNC-1"): Equipment(id="CNC-1", revision="equipment-r1"),
        }
        self.lots = (Lot(id="LOT-1", revision="lot-r1", order_id="ORDER-1"),)
        self.components = (
            SerializedComponent(
                id="COMPONENT-1", revision="component-r1", lot_id="LOT-1"
            ),
        )

    def begin_consistent_read(self) -> None:
        return None

    def get(self, model: type, identity: str):
        return self.values.get((model, identity))

    def lots_for_order(self, order_id: str):
        assert order_id == "ORDER-1"
        return self.lots

    def components_for_lot(self, lot_id: str):
        return tuple(item for item in self.components if item.lot_id == lot_id)


def request() -> SimulatorIdentitySnapshotRequestV1:
    return SimulatorIdentitySnapshotRequestV1(
        contract_version="core.simulator-identity-snapshot.v1",
        order_id="ORDER-1",
        world_id="SYNTHETIC-WORLD-1",
        simulation_run_id="simrun-sha256:" + "a" * 64,
        branch_id="PRIMARY",
    )


def test_query_returns_exact_core_refs_and_context_with_content_digest() -> None:
    result = query_simulator_identity_snapshot_v1(
        cast(CoreRepository, Repository()), request()
    )
    assert (result.world_id, result.simulation_run_id, result.branch_id) == (
        "SYNTHETIC-WORLD-1",
        "simrun-sha256:" + "a" * 64,
        "PRIMARY",
    )
    assert result.product_family == ProductFamily(id="FAMILY-1", revision="family-r1")
    assert [item.id for item in result.components] == ["COMPONENT-1"]
    assert result.core_snapshot_digest.startswith("sha256:")
    assert (
        SimulatorIdentitySnapshotV1.model_validate_json(result.model_dump_json())
        == result
    )
    schema = json.loads(
        (CONTRACTS / "simulator-identity-snapshot.v1.schema.json").read_text()
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(result.model_dump(mode="json"))
    assert schema == SimulatorIdentitySnapshotV1.model_json_schema()


def test_checked_in_fixture_is_test_only_and_schema_valid() -> None:
    data = json.loads(
        (CONTRACTS / "simulator-identity-snapshot.contract-test.json").read_text()
    )
    schema = json.loads(
        (CONTRACTS / "simulator-identity-snapshot.v1.schema.json").read_text()
    )
    Draft202012Validator(schema).validate(data)
    result = SimulatorIdentitySnapshotV1.model_validate(data)
    assert result.order.id.startswith("TEST-")
    assert result.world_id.startswith("TEST-")


def test_missing_product_family_is_explicit_and_not_invented() -> None:
    result = query_simulator_identity_snapshot_v1(
        cast(CoreRepository, Repository(with_family=False)), request()
    )
    assert result.order.product_family_id is None
    assert result.product_family is None


def test_request_schema_requires_exact_simulation_context() -> None:
    request_value = request()
    schema = json.loads(
        (CONTRACTS / "simulator-identity-snapshot-request.v1.schema.json").read_text()
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(request_value.model_dump(mode="json"))
    assert schema == SimulatorIdentitySnapshotRequestV1.model_json_schema()
    with pytest.raises(ValidationError):
        SimulatorIdentitySnapshotRequestV1.model_validate(
            {
                "contract_version": "core.simulator-identity-snapshot.v1",
                "order_id": "ORDER-1",
            }
        )


def test_dangling_family_reference_fails_closed() -> None:
    repository = Repository()
    repository.values.pop((ProductFamily, "FAMILY-1"))
    with pytest.raises(QueryReferenceError, match="MISSING_PRODUCT_FAMILY"):
        query_simulator_identity_snapshot_v1(
            cast(CoreRepository, repository), request()
        )


def test_digest_detects_reference_or_revision_change() -> None:
    result = query_simulator_identity_snapshot_v1(
        cast(CoreRepository, Repository()), request()
    )
    data = json.loads(result.model_dump_json())
    data["components"][0]["revision"] = "component-r2"
    with pytest.raises(ValidationError, match="core_snapshot_digest"):
        SimulatorIdentitySnapshotV1.model_validate(data)


def test_digest_is_reproducible_for_same_query_content() -> None:
    first = query_simulator_identity_snapshot_v1(
        cast(CoreRepository, Repository()), request()
    )
    second = query_simulator_identity_snapshot_v1(
        cast(CoreRepository, Repository()), request()
    )
    assert first.core_snapshot_digest == second.core_snapshot_digest
