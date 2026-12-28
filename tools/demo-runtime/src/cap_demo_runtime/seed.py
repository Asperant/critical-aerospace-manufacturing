from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

import psycopg
from manufacturing_core.commands import (
    CommandTarget,
    DispatchLot,
    FreshnessPrecondition,
)
from manufacturing_core.domain import (
    Equipment,
    Lot,
    ManufacturingRoute,
    ProductionOrder,
    ProductionOrderWithSchedulingFacts,
    RouteVisit,
)
from manufacturing_core.repository import CoreRepository
from manufacturing_core.transitions import CoreTransitionService
from manufacturing_simulator import Kernel, ScenarioEngine, fifo
from manufacturing_simulator.operations import (
    KINDS,
    EquipmentSpec,
    FacilityConfig,
    LotSpec,
    OperationalFacility,
    ReplayCheckpointV1,
    RouteSpec,
    VisitSpec,
    publish_physical_state_v1,
    scenario_config,
)
from manufacturing_simulator.serialization import (
    event_sequence_digest,
    final_state_digest,
)
from psycopg.rows import DictRow, dict_row

from cap_demo_runtime.history_seed import (
    HISTORY_ALL_LOT_IDS,
    ensure_history_identity_seed_if_enabled,
    ensure_independent_history_cohort_seed_if_enabled,
    ensure_m2_tardiness_cohort_seed_if_enabled,
)


def main() -> None:
    dsn = os.environ["CAP_CORE_DSN"]
    with psycopg.Connection[DictRow].connect(dsn, row_factory=dict_row) as connection:
        repository = CoreRepository(connection)
        with connection.transaction():
            ensure_history_identity_seed_if_enabled(repository)
            ensure_independent_history_cohort_seed_if_enabled(repository)
            ensure_m2_tardiness_cohort_seed_if_enabled(repository)
            if repository.get(Equipment, "DEMO-CNC-01") is None:
                repository.insert(
                    Equipment(id="DEMO-CNC-01", revision="equipment-rev-1")
                )
            if repository.get(ManufacturingRoute, "DEMO-ROUTE") is None:
                repository.insert(
                    ManufacturingRoute(
                        id="DEMO-ROUTE",
                        revision="route-rev-1",
                        visits=(
                            RouteVisit(
                                id="DEMO-VISIT-1",
                                revision="visit-rev-1",
                                route_id="DEMO-ROUTE",
                                operation_class_id="ROUGH-MACHINING",
                                equipment_id="DEMO-CNC-01",
                            ),
                        ),
                    )
                )
            if repository.get(ProductionOrder, "DEMO-ORDER-001") is None:
                repository.insert(
                    ProductionOrderWithSchedulingFacts(
                        id="DEMO-ORDER-001",
                        revision="order-rev-1",
                        route_id="DEMO-ROUTE",
                        priority=50,
                        due_at=datetime(2027, 1, 1, tzinfo=UTC),
                    )
                )
            if repository.get(Lot, "DEMO-LOT-001") is None:
                repository.insert(
                    Lot(
                        id="DEMO-LOT-001",
                        revision="lot-rev-1",
                        order_id="DEMO-ORDER-001",
                    )
                )
                # Provision one normal, visible Twin state before the presenter
                # runs the hold command.  The queued state is fixture setup; the
                # dispatch itself uses the real Core transition service and
                # transactional outbox, so the first Twin projection is still a
                # genuine Core event rather than a hand-written Twin row.
                connection.execute(
                    "UPDATE core.lot_state SET execution_state='QUEUED' "
                    "WHERE id='DEMO-LOT-001'"
                )
                dispatch = DispatchLot(
                    command_id=uuid5(
                        NAMESPACE_URL, "cap-demo/WP-DOC-004/DEMO-LOT-001/dispatch"
                    ),
                    idempotency_key="wp-doc-004-demo-dispatch",
                    world_id="DEMO-WORLD",
                    correlation_id="wp-doc-004-demo-dispatch",
                    target=CommandTarget(entity_type="Lot", entity_id="DEMO-LOT-001"),
                    expected=FreshnessPrecondition(expected_revision="lot-rev-1"),
                    operation_id="DEMO-VISIT-1",
                    resource_id="DEMO-CNC-01",
                )
                # This bootstrap fixture exercises the exact dispatch
                # permission. It does not define a runtime user or role grant.
                CoreTransitionService(connection).dispatch_lot(
                    {"core.lot.dispatch"},
                    dispatch,
                    resource_available=True,
                    expected_world_id="DEMO-WORLD",
                )
    print("seeded DEMO-WORLD / DEMO-LOT-001 through Core repository")
    Path("/tmp/cap-demo-seed.done").touch()


def _publish_initial_physical_cut(*, force_refresh: bool = False) -> None:
    """Run one real Simulator cut from canonical Core definitions.

    The one-shot bootstrap publishes only when no snapshot exists; the separate
    post-Keycloak Simulator owner job can request a new exact run. A
    non-runnable/held Core state is left alone, so the facility reader remains
    fail-closed until Simulator publishes a valid cut.
    """
    dsn = os.environ.get("CAP_SIMULATOR_DSN", "").strip()
    if not dsn:
        raise RuntimeError("Simulator runtime persistence identity is required")
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.Connection[DictRow].connect(
        dsn, row_factory=dict_row, connect_timeout=10
    ) as connection:
        if (
            not force_refresh
            and connection.execute(
                "SELECT 1 FROM simulator.physical_state_snapshot "
                "WHERE world_id=%s AND branch_id=%s LIMIT 1",
                ("DEMO-WORLD", "PRIMARY"),
            ).fetchone()
        ):
            return
        lots = connection.execute(
            "SELECT l.id AS lot_id, o.id AS order_id, o.route_id, "
            "EXISTS (SELECT 1 FROM core.material_hold h "
            "WHERE h.lot_id=l.id AND h.status='ACTIVE') AS held "
            "FROM core.lot l JOIN core.production_order o ON o.id=l.order_id "
            "WHERE NOT (l.id = ANY(%s)) ORDER BY l.id",
            (list(HISTORY_ALL_LOT_IDS),),
        ).fetchall()
        if not lots or any(row["held"] for row in lots):
            return
        route_rows = connection.execute(
            "SELECT r.id AS route_id, r.revision AS route_revision, v.id AS visit_id, "
            "v.operation_class_id, v.equipment_id "
            "FROM core.manufacturing_route r JOIN core.route_visit v ON v.route_id=r.id "
            "WHERE EXISTS (SELECT 1 FROM core.production_order o JOIN core.lot l "
            "ON l.order_id=o.id WHERE o.route_id=r.id AND NOT (l.id = ANY(%s))) "
            "ORDER BY r.id, v.position",
            (list(HISTORY_ALL_LOT_IDS),),
        ).fetchall()
        if not route_rows:
            return
        routes_by_id: dict[str, tuple[str, list[VisitSpec]]] = {}
        equipment_classes: dict[str, set[str]] = {}
        for row in route_rows:
            route = routes_by_id.setdefault(
                str(row["route_id"]), (str(row["route_revision"]), [])
            )
            visit = VisitSpec(
                str(row["visit_id"]),
                str(row["operation_class_id"]),
                (str(row["equipment_id"]),),
                2,
            )
            route[1].append(visit)
            equipment_classes.setdefault(str(row["equipment_id"]), set()).add(
                str(row["operation_class_id"])
            )
        config = FacilityConfig(
            world_id="DEMO-WORLD",
            equipment=tuple(
                EquipmentSpec(identity, tuple(sorted(classes)))
                for identity, classes in sorted(equipment_classes.items())
            ),
            routes=tuple(
                RouteSpec(identity, route[0], tuple(route[1]))
                for identity, route in sorted(routes_by_id.items())
            ),
            lots=tuple(
                LotSpec(str(row["lot_id"]), str(row["order_id"]), str(row["route_id"]))
                for row in lots
            ),
        )
        scenario = scenario_config(
            config, seed=4242, horizon=1, scenario_id="demo-primary-bootstrap"
        )
        world = ScenarioEngine(KINDS).initialize(scenario)
        facility = OperationalFacility(config, provider=fifo())
        kernel = Kernel(world, facility.handlers())
        result = kernel.run(until=0, max_events=10_000)
        run_id = f"demo-primary-{uuid4()}"
        view = facility.physical_view(
            result.now, simulation_run_id=run_id, branch_id="PRIMARY"
        )
        checkpoint = ReplayCheckpointV1(
            scenario={
                "id": scenario.scenario_id,
                "version": scenario.scenario_version,
                "config_digest": config.digest(),
            },
            seed=4242,
            processed_events=result.processed,
            event_sequence_digest=event_sequence_digest(kernel.records()),
            final_state_digest=final_state_digest(world),
        )
        with (
            psycopg.Connection[DictRow].connect(
                dsn, row_factory=dict_row, connect_timeout=10
            ) as publish_connection,
            publish_connection.transaction(),
        ):
            publish_physical_state_v1(
                publish_connection,
                view,
                checkpoint,
                exclude_lot_ids=HISTORY_ALL_LOT_IDS,
            )


if __name__ == "__main__":
    main()
