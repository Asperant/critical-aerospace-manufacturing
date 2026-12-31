"""Real PostgreSQL 18 concurrency, phantom-INSERT lock, and multi-writer serialization tests."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from conftest import Database
from manufacturing_core.database import connect_runtime
from manufacturing_core.domain import (
    Equipment,
    Lot,
    ManufacturingRoute,
    ProductionOrderWithSchedulingFacts,
    RouteVisit,
)
from manufacturing_core.lifecycle import LotLifecycle
from manufacturing_core.repository import CoreRepository
from manufacturing_core.schedule_source_cut import read_canonical_scheduling_source_cut
from manufacturing_core.transitions import TransitionRepository

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 31, 1, 0, tzinfo=UTC)


def _seed_canonical_baseline(dsn: str, prefix: str) -> None:
    with connect_runtime(dsn) as conn, conn.transaction():
        repo = CoreRepository(conn)
        repo.insert(Equipment(id=f"{prefix}-EQ-1", revision="eq-r1"))
        repo.insert(
            ManufacturingRoute(
                id=f"{prefix}-RT-1",
                revision="rt-r1",
                visits=(
                    RouteVisit(
                        route_id=f"{prefix}-RT-1",
                        id="V-1",
                        revision="v-r1",
                        operation_class_id="OP-1",
                        equipment_id=f"{prefix}-EQ-1",
                    ),
                ),
            )
        )
        repo.insert(
            ProductionOrderWithSchedulingFacts(
                id=f"{prefix}-ORD-1",
                revision="ord-r1",
                route_id=f"{prefix}-RT-1",
                priority=10,
                due_at=NOW + timedelta(days=1),
            )
        )
        repo.insert(
            Lot(
                id=f"{prefix}-LOT-1",
                revision="lot-r1",
                order_id=f"{prefix}-ORD-1",
            )
        )


def test_phantom_insert_is_blocked_while_source_cut_holds_shared_lock(
    database: Database,
) -> None:
    _seed_canonical_baseline(database.runtime_dsn, "PHANTOM")
    reader_acquired = threading.Event()
    writer_finished = threading.Event()
    events: list[str] = []

    def _reader() -> None:
        with connect_runtime(database.runtime_dsn) as conn, conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cut1 = read_canonical_scheduling_source_cut(
                conn,
                world_id="DEMO-WORLD",
                run_id="run-1",
                branch_id="PRIMARY",
                lock_for_share=True,
            )
            reader_acquired.set()
            time.sleep(0.25)
            cut2 = read_canonical_scheduling_source_cut(
                conn,
                world_id="DEMO-WORLD",
                run_id="run-1",
                branch_id="PRIMARY",
                lock_for_share=True,
            )
            assert cut1.source_digest == cut2.source_digest
            assert not writer_finished.is_set()
            events.append("reader_committed")

    def _writer() -> None:
        assert reader_acquired.wait(timeout=5.0)
        with connect_runtime(database.runtime_dsn) as conn, conn.transaction():
            CoreRepository(conn).insert(
                Lot(
                    id="PHANTOM-LOT-2",
                    revision="lot-r2",
                    order_id="PHANTOM-ORD-1",
                )
            )
        writer_finished.set()
        events.append("writer_committed")

    t_reader = threading.Thread(target=_reader)
    t_writer = threading.Thread(target=_writer)
    t_reader.start()
    t_writer.start()
    t_reader.join(timeout=10.0)
    t_writer.join(timeout=10.0)

    assert events == ["reader_committed", "writer_committed"]


def test_equipment_order_and_lot_update_are_serialized_with_source_cut(
    database: Database,
) -> None:
    _seed_canonical_baseline(database.runtime_dsn, "MULTI")
    reader_ready = threading.Event()
    writer_events: list[str] = []

    def _reader() -> None:
        with connect_runtime(database.runtime_dsn) as conn, conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            read_canonical_scheduling_source_cut(
                conn,
                world_id="DEMO-WORLD",
                run_id="run-1",
                branch_id="PRIMARY",
                lock_for_share=True,
            )
            reader_ready.set()
            time.sleep(0.25)
            writer_events.append("reader_done")

    def _eq_order_writer() -> None:
        assert reader_ready.wait(timeout=5.0)
        with connect_runtime(database.runtime_dsn) as conn, conn.transaction():
            repo = CoreRepository(conn)
            repo.insert(Equipment(id="MULTI-EQ-2", revision="eq-r2"))
            repo.insert(
                ProductionOrderWithSchedulingFacts(
                    id="MULTI-ORD-2",
                    revision="ord-r2",
                    route_id="MULTI-RT-1",
                    priority=20,
                    due_at=NOW + timedelta(days=2),
                )
            )
        writer_events.append("eq_order_inserted")

    def _lot_transition_writer() -> None:
        assert reader_ready.wait(timeout=5.0)
        with connect_runtime(database.runtime_dsn) as conn, conn.transaction():
            TransitionRepository(conn).transition_lot(
                "MULTI-LOT-1", LotLifecycle.RELEASED, "lot-r1"
            )
        writer_events.append("lot_updated")

    t_r = threading.Thread(target=_reader)
    t_w1 = threading.Thread(target=_eq_order_writer)
    t_w2 = threading.Thread(target=_lot_transition_writer)
    t_r.start()
    t_w1.start()
    t_w2.start()
    t_r.join(timeout=10.0)
    t_w1.join(timeout=10.0)
    t_w2.join(timeout=10.0)

    assert writer_events[0] == "reader_done"
    assert set(writer_events[1:]) == {"eq_order_inserted", "lot_updated"}
