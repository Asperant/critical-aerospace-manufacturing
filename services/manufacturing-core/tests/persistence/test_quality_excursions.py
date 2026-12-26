"""Real disposable PostgreSQL persistence checks for CHG-157."""

from uuid import uuid4

import psycopg
import pytest
from conftest import Database
from manufacturing_core.authz import CORE_COMMAND_PERMISSIONS
from manufacturing_core.database import connect
from manufacturing_core.domain import (
    Lot,
    ManufacturingRoute,
    ProductionOrder,
    SerializedComponent,
)
from manufacturing_core.quality_excursions import (
    QualityExcursionComponentRefV1,
    QualityExcursionProducerEventV1,
    QualityExcursionRejected,
    QualityExcursionRejection,
    TrustedQualityExcursionProducer,
    record_quality_excursion_v1,
)
from manufacturing_core.repository import CoreRepository
from psycopg import errors
from psycopg.rows import DictRow

pytestmark = pytest.mark.integration


def _event(
    suffix: str, *, component_revision: str = "component-r1"
) -> QualityExcursionProducerEventV1:
    return QualityExcursionProducerEventV1(
        contract_version="core.quality-excursion.v1",
        incident_id=f"INC-{suffix}",
        source_event_id=f"QUALITY-EVENT-{suffix}",
        source_revision="quality-r7",
        idempotency_key=f"idem-{suffix}",
        world_id="world-exact",
        simulation_run_id="run-exact",
        branch_id="branch-exact",
        base_revision="core-context-r8",
        affected_components=(
            QualityExcursionComponentRefV1(
                component_id=f"COMP-{suffix}", expected_revision=component_revision
            ),
        ),
    )


def _seed(conn: psycopg.Connection[DictRow], suffix: str) -> None:
    repo = CoreRepository(conn)
    repo.insert(
        ManufacturingRoute(id=f"ROUTE-{suffix}", revision="route-r1", visits=())
    )
    repo.insert(
        ProductionOrder(
            id=f"ORDER-{suffix}", revision="order-r1", route_id=f"ROUTE-{suffix}"
        )
    )
    repo.insert(Lot(id=f"LOT-{suffix}", revision="lot-r1", order_id=f"ORDER-{suffix}"))
    repo.insert(
        SerializedComponent(
            id=f"COMP-{suffix}", revision="component-r1", lot_id=f"LOT-{suffix}"
        )
    )


def test_confirmed_quality_source_is_atomic_core_derived_and_idempotent(
    database: Database,
) -> None:
    suffix = uuid4().hex
    producer = TrustedQualityExcursionProducer(
        producer_id="quality-decision-producer",
        permissions=frozenset({CORE_COMMAND_PERMISSIONS["RecordQualityExcursion"]}),
    )
    with connect(database.migration_dsn) as conn, conn.transaction(force_rollback=True):
        _seed(conn, suffix)
        event = _event(suffix)
        accepted = record_quality_excursion_v1(conn, event, producer)
        assert accepted.idempotent_replay is False
        binding = accepted.record.affected_components[0]
        assert (binding.component_id, binding.lot_id, binding.order_id) == (
            f"COMP-{suffix}",
            f"LOT-{suffix}",
            f"ORDER-{suffix}",
        )
        assert (
            binding.component_revision,
            binding.lot_revision,
            binding.order_revision,
        ) == (
            "component-r1",
            "lot-r1",
            "order-r1",
        )
        replay = record_quality_excursion_v1(conn, event, producer)
        assert replay.idempotent_replay is True
        assert replay.record == accepted.record
        excursion_count = conn.execute(
            "SELECT count(*) AS n FROM core.quality_excursion"
        ).fetchone()
        component_count = conn.execute(
            "SELECT count(*) AS n FROM core.quality_excursion_component"
        ).fetchone()
        assert excursion_count is not None and excursion_count["n"] == 1
        assert component_count is not None and component_count["n"] == 1


def test_quality_source_rejects_stale_components_conflicts_and_unauthorized_producers(
    database: Database,
) -> None:
    suffix = uuid4().hex
    allowed = TrustedQualityExcursionProducer(
        producer_id="quality-decision-producer",
        permissions=frozenset({"core.quality-excursion.record"}),
    )
    denied = TrustedQualityExcursionProducer(
        producer_id="unrelated-producer", permissions=frozenset({"core.lot.dispatch"})
    )
    with connect(database.migration_dsn) as conn, conn.transaction(force_rollback=True):
        _seed(conn, suffix)
        with pytest.raises(QualityExcursionRejected) as unauthorized:
            record_quality_excursion_v1(conn, _event(suffix), denied)
        assert (
            unauthorized.value.code is QualityExcursionRejection.UNAUTHORIZED_PRODUCER
        )

        stale = _event(suffix, component_revision="old-component-r0")
        with pytest.raises(QualityExcursionRejected) as revision_error:
            record_quality_excursion_v1(conn, stale, allowed)
        assert (
            revision_error.value.code
            is QualityExcursionRejection.COMPONENT_REVISION_STALE
        )
        excursion_count = conn.execute(
            "SELECT count(*) AS n FROM core.quality_excursion"
        ).fetchone()
        assert excursion_count is not None and excursion_count["n"] == 0

        first = record_quality_excursion_v1(conn, _event(suffix), allowed)
        changed = _event(suffix).model_copy(update={"source_revision": "quality-r8"})
        with pytest.raises(QualityExcursionRejected) as conflict:
            record_quality_excursion_v1(conn, changed, allowed)
        assert conflict.value.code is QualityExcursionRejection.SOURCE_CONFLICT
        assert first.record.source_revision == "quality-r7"


def test_quality_source_rejects_missing_component_without_partial_record(
    database: Database,
) -> None:
    suffix = uuid4().hex
    producer = TrustedQualityExcursionProducer(
        producer_id="quality-decision-producer",
        permissions=frozenset({"core.quality-excursion.record"}),
    )
    missing = QualityExcursionProducerEventV1.model_validate(
        {
            **_event(suffix).model_dump(),
            "affected_components": (
                {"component_id": f"MISSING-{suffix}", "expected_revision": "r1"},
            ),
        }
    )
    with connect(database.migration_dsn) as conn, conn.transaction(force_rollback=True):
        _seed(conn, suffix)
        with pytest.raises(QualityExcursionRejected) as error:
            record_quality_excursion_v1(conn, missing, producer)
        assert error.value.code is QualityExcursionRejection.COMPONENT_NOT_FOUND
        excursion_count = conn.execute(
            "SELECT count(*) AS n FROM core.quality_excursion"
        ).fetchone()
        assert excursion_count is not None and excursion_count["n"] == 0


def test_quality_source_and_associations_reject_database_mutation(
    database: Database,
) -> None:
    suffix = uuid4().hex
    producer = TrustedQualityExcursionProducer(
        producer_id="quality-decision-producer",
        permissions=frozenset({"core.quality-excursion.record"}),
    )
    with connect(database.migration_dsn) as conn, conn.transaction(force_rollback=True):
        _seed(conn, suffix)
        record_quality_excursion_v1(conn, _event(suffix), producer)
        with (
            pytest.raises(errors.RaiseException, match="append-only"),
            conn.transaction(),
        ):
            conn.execute(
                "UPDATE core.quality_excursion SET source_revision = 'changed' "
                "WHERE incident_id = %s",
                (f"INC-{suffix}",),
            )
        with (
            pytest.raises(errors.RaiseException, match="append-only"),
            conn.transaction(),
        ):
            conn.execute(
                "DELETE FROM core.quality_excursion_component WHERE incident_id = %s",
                (f"INC-{suffix}",),
            )
