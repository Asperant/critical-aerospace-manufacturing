"""Internal insert/read mapping. Caller owns the transaction and authorization.

No endpoint, generic update, lifecycle transition or externally published query
contract is provided. Errors propagate so the caller can roll back the unit of work.
"""

from typing import TypeVar

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus
from psycopg.rows import DictRow

from manufacturing_core.domain import (
    Entity,
    Equipment,
    Lot,
    ManufacturingRoute,
    ProductFamily,
    ProductionOrder,
    ProductionOrderWithFamily,
    ProductionOrderWithSchedulingFacts,
    RouteVisit,
    SerializedComponent,
)
from manufacturing_core.lifecycle import (
    LotState,
    ProductionOrderState,
    SerializedComponentState,
)
from manufacturing_core.schedule_source_cut import (
    CANONICAL_SOURCE_CUT_TABLES,
    acquire_canonical_source_cut_write_lock,
)

T = TypeVar("T", bound=Entity)
TABLES: dict[type[Entity], str] = {
    Equipment: "equipment",
    ProductFamily: "product_family",
    ManufacturingRoute: "manufacturing_route",
    ProductionOrder: "production_order",
    ProductionOrderWithFamily: "production_order",
    ProductionOrderWithSchedulingFacts: "production_order",
    Lot: "lot",
    SerializedComponent: "serialized_component",
}


class CoreRepository:
    def __init__(self, connection: psycopg.Connection[DictRow]) -> None:
        self.connection = connection

    def begin_consistent_read(self) -> None:
        """Require a repeatable, read-only transaction before snapshot reads."""
        if self.connection.info.transaction_status is not TransactionStatus.IDLE:
            raise RuntimeError("identity snapshot requires an idle Core connection")
        self.connection.execute(
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
        )

    def insert(self, entity: Entity) -> None:
        table = TABLES[type(entity)]
        data = entity.model_dump(exclude={"visits"})
        # Nested transaction provides a savepoint when the caller is already
        # in a transaction; a failed visit cannot leave a partial route.
        with self.connection.transaction():
            if table in CANONICAL_SOURCE_CUT_TABLES:
                acquire_canonical_source_cut_write_lock(self.connection)
            self.connection.execute(
                sql.SQL("INSERT INTO core.{} ({}) VALUES ({})").format(
                    sql.Identifier(table),
                    sql.SQL(", ").join(map(sql.Identifier, data)),
                    sql.SQL(", ").join(sql.Placeholder() for _ in data),
                ),
                list(data.values()),
            )
            if isinstance(entity, ManufacturingRoute):
                for position, visit in enumerate(entity.visits):
                    self.connection.execute(
                        "INSERT INTO core.route_visit "
                        "(route_id, id, revision, position, operation_class_id, equipment_id) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        (
                            visit.route_id,
                            visit.id,
                            visit.revision,
                            position,
                            visit.operation_class_id,
                            visit.equipment_id,
                        ),
                    )
            else:
                state_model = None
                if isinstance(
                    entity,
                    ProductionOrder
                    | ProductionOrderWithFamily
                    | ProductionOrderWithSchedulingFacts,
                ):
                    state_model = ProductionOrderState
                elif isinstance(entity, Lot):
                    state_model = LotState
                elif isinstance(entity, SerializedComponent):
                    state_model = SerializedComponentState
                if state_model is not None:
                    state = state_model(id=entity.id, revision=entity.revision)
                    state_data = state.model_dump(mode="json")
                    self.connection.execute(
                        sql.SQL("INSERT INTO core.{} ({}) VALUES ({})").format(
                            sql.Identifier(f"{table}_state"),
                            sql.SQL(", ").join(map(sql.Identifier, state_data)),
                            sql.SQL(", ").join(sql.Placeholder() for _ in state_data),
                        ),
                        list(state_data.values()),
                    )

    def get(self, model: type[T], identity: str) -> T | None:
        if model is ProductionOrder:
            query = (
                "SELECT id, revision, route_id FROM core.production_order WHERE id = %s"
            )
        elif model is ProductionOrderWithFamily:
            query = (
                "SELECT id, revision, route_id, product_family_id "
                "FROM core.production_order WHERE id = %s"
            )
        elif model is ProductionOrderWithSchedulingFacts:
            query = (
                "SELECT id, revision, route_id, priority, due_at "
                "FROM core.production_order WHERE id = %s"
            )
        else:
            query = sql.SQL("SELECT * FROM core.{} WHERE id = %s").format(
                sql.Identifier(TABLES[model])
            )
        row = self.connection.execute(query, (identity,)).fetchone()
        if row is None:
            return None
        if model is ManufacturingRoute:
            visits = self.connection.execute(
                "SELECT route_id, id, revision, operation_class_id, equipment_id "
                "FROM core.route_visit WHERE route_id = %s ORDER BY position",
                (identity,),
            ).fetchall()
            row["visits"] = tuple(RouteVisit.model_validate(visit) for visit in visits)
        return model.model_validate(row)

    def lots_for_order(self, order_id: str) -> tuple[Lot, ...]:
        rows = self.connection.execute(
            "SELECT id, revision, order_id FROM core.lot WHERE order_id = %s ORDER BY id",
            (order_id,),
        ).fetchall()
        return tuple(Lot.model_validate(row) for row in rows)

    def components_for_lot(self, lot_id: str) -> tuple[SerializedComponent, ...]:
        rows = self.connection.execute(
            "SELECT id, revision, lot_id FROM core.serialized_component "
            "WHERE lot_id = %s ORDER BY id",
            (lot_id,),
        ).fetchall()
        return tuple(SerializedComponent.model_validate(row) for row in rows)

    def get_state(
        self,
        model: type[ProductionOrderState | LotState | SerializedComponentState],
        identity: str,
    ) -> ProductionOrderState | LotState | SerializedComponentState | None:
        tables = {
            ProductionOrderState: "production_order_state",
            LotState: "lot_state",
            SerializedComponentState: "serialized_component_state",
        }
        row = self.connection.execute(
            sql.SQL("SELECT * FROM core.{} WHERE id = %s").format(
                sql.Identifier(tables[model])
            ),
            (identity,),
        ).fetchone()
        return None if row is None else model.model_validate(row)
