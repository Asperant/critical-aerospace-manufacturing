"""Unit tests for Core canonical scheduling source cut and revision fingerprint."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from manufacturing_core.schedule_source_cut import read_canonical_scheduling_source_cut


class _FakeCursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[dict[str, Any]]:
        return self._rows


class _FakeConn:
    def __init__(self, data: dict[str, list[dict[str, Any]]]) -> None:
        self._data = data
        self.queries: list[str] = []

    def execute(self, sql: str, _params: Any = None) -> _FakeCursor:
        self.queries.append(sql)
        for table in (
            "core.equipment",
            "core.production_order_state",
            "core.production_order",
            "core.route_visit",
            "core.lot_state",
            "core.lot",
        ):
            if f"FROM {table}" in sql:
                return _FakeCursor(self._data.get(table, []))
        return _FakeCursor([])


def _base_data(
    *, priority: int = 10, lot_rev: str = "lot-r1", lot_state: str = "RELEASED"
) -> dict[str, list[dict[str, Any]]]:
    return {
        "core.equipment": [{"id": "EQ-1", "revision": "eq-r1"}],
        "core.production_order": [
            {
                "id": "ORD-1",
                "revision": "ord-r1",
                "route_id": "RT-1",
                "priority": priority,
                "due_at": datetime(2026, 12, 31, 12, 0, tzinfo=UTC),
            }
        ],
        "core.production_order_state": [
            {"id": "ORD-1", "revision": "ord-st-r1", "lifecycle_state": "RELEASED"}
        ],
        "core.route_visit": [
            {
                "route_id": "RT-1",
                "id": "VIS-1",
                "revision": "vis-r1",
                "position": 1,
                "operation_class_id": "OP-MILL",
                "equipment_id": "EQ-1",
            }
        ],
        "core.lot": [{"id": "LOT-1", "revision": lot_rev, "order_id": "ORD-1"}],
        "core.lot_state": [
            {
                "id": "LOT-1",
                "revision": "lot-st-r1",
                "lifecycle_state": lot_state,
                "execution_state": "READY",
            }
        ],
    }


def test_source_cut_separates_revision_fingerprint_from_content_digest() -> None:
    conn1 = _FakeConn(_base_data(priority=10))
    cut1 = read_canonical_scheduling_source_cut(
        conn1,
        world_id="DEMO-WORLD",
        run_id="run-1",
        branch_id="PRIMARY",
        lock_for_share=True,
    )
    assert cut1.source_revision_id.startswith("rev-fp-v1:")
    assert cut1.source_digest.startswith("sha256:")
    assert cut1.source_revision_id != cut1.source_digest
    assert any("pg_advisory_xact_lock_shared" in q for q in conn1.queries)
    assert all("FOR SHARE" in q for q in conn1.queries if "FROM core.lot" in q)
    assert ("LOT-1", "VIS-1") in cut1.lot_visit_pairs
    assert "EQ-1" in cut1.equipment_ids

    # Content (priority) changes without entity revision bump -> fingerprint stays same, digest changes
    conn2 = _FakeConn(_base_data(priority=99))
    cut2 = read_canonical_scheduling_source_cut(
        conn2,
        world_id="DEMO-WORLD",
        run_id="run-1",
        branch_id="PRIMARY",
        lock_for_share=False,
    )
    assert cut2.source_revision_id == cut1.source_revision_id
    assert cut2.source_digest != cut1.source_digest


def test_source_cut_excludes_terminal_lots() -> None:
    conn = _FakeConn(_base_data(lot_state="COMPLETED"))
    cut = read_canonical_scheduling_source_cut(
        conn, world_id="DEMO-WORLD", run_id="run-1", branch_id="PRIMARY"
    )
    assert cut.lot_visit_pairs == frozenset()
    assert cut.equipment_ids == frozenset({"EQ-1"})
