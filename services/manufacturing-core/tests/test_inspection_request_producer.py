"""WP-CORE-005 / WP-VIS-001 Core InspectionRequested outbox producer tests."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from manufacturing_core.domain import Lot, SerializedComponent
from manufacturing_core.inspection_request import (
    CoreInspectionRequestCommand,
    CoreInspectionRequestProducer,
    InspectionRequestError,
    deterministic_inspection_outbox_id,
)
from psycopg.pq import TransactionStatus

NOW = datetime(2026, 12, 23, 3, 20, tzinfo=UTC)


def _artifact_ref(
    *, world_id: str = "DEMO-WORLD", artifact_class: str = "OPERATIONAL_EVIDENCE"
) -> dict[str, Any]:
    return {
        "schema": "cap.artifact-ref/v1",
        "artifact_id": "art-vis-001",
        "artifact_type": "inspection_image",
        "artifact_class": artifact_class,
        "retention_class": "RC-B",
        "content_type": "image/png",
        "format_version": "png/1",
        "sha256": "a" * 64,
        "size_bytes": 128,
        "storage": {"bucket": "cap-artifacts-rc-b", "key": "inspection/test.png"},
        "logical_owner": "manufacturing-core",
        "producer": {"service": "manufacturing-core", "version": "0.1.0"},
        "classification": "INTERNAL",
        "context": {
            "world_id": world_id,
            "simulation_run_id": "simrun-001",
            "branch_id": "PRIMARY",
        },
        "provenance": {
            "source_artifacts": [],
            "source_refs": ["inspection_request:IR-001"],
        },
    }


class _FakeCursor:
    def __init__(self, row: Any) -> None:
        self._row = row

    def fetchone(self) -> Any:
        return self._row


class _FakeConn:
    def __init__(self, *, held: bool = False, visit_exists: bool = True) -> None:
        self.info: Any = SimpleNamespace(transaction_status=TransactionStatus.INTRANS)
        self.held = held
        self.visit_exists = visit_exists
        self.lot = Lot(
            id="SIM-HISTORY-LOT-001",
            revision="lot-r1",
            order_id="SIM-HISTORY-ORDER-001",
        )
        self.component = SerializedComponent(
            id="SIM-HISTORY-COMPONENT-001",
            revision="component-r1",
            lot_id="SIM-HISTORY-LOT-001",
        )
        self.outbox_rows: dict[str, dict[str, Any]] = {}

    def execute(self, sql_text: str, params: tuple[Any, ...] = ()) -> _FakeCursor:
        if "FROM core.material_hold" in sql_text:
            return _FakeCursor({"1": 1} if self.held else None)
        if "FROM core.route_visit" in sql_text:
            return _FakeCursor({"id": params[1]} if self.visit_exists else None)
        if "SELECT outbox_id, event" in sql_text:
            row = self.outbox_rows.get(str(params[0]))
            return _FakeCursor(row)
        if "INSERT INTO core.outbox" in sql_text:
            outbox_id = str(params[0])
            event_json = params[1].obj if hasattr(params[1], "obj") else params[1]
            self.outbox_rows[outbox_id] = {
                "outbox_id": outbox_id,
                "event": event_json,
                "created_at": params[3],
                "attempt_count": 0,
                "last_error": None,
                "publication_status": "PENDING",
            }
            return _FakeCursor(None)
        return _FakeCursor(None)


def _wire_repo(producer: CoreInspectionRequestProducer, conn: _FakeConn) -> None:
    def fake_get(model: Any, identity: str) -> Any:
        if model is Lot and identity == conn.lot.id:
            return conn.lot
        if model is SerializedComponent and identity == conn.component.id:
            return conn.component
        return None

    producer._repo = cast(Any, SimpleNamespace(get=fake_get))


def _cmd(**overrides: Any) -> CoreInspectionRequestCommand:
    base: dict[str, Any] = {
        "idempotency_key": "req-001:component-r1",
        "world_id": "DEMO-WORLD",
        "simulation_run_id": "simrun-001",
        "branch_id": "PRIMARY",
        "inspection_request_id": "IR-001",
        "inspection_run_id": "IRUN-001",
        "lot_id": "SIM-HISTORY-LOT-001",
        "lot_revision": "lot-r1",
        "serialized_component_id": "SIM-HISTORY-COMPONENT-001",
        "serialized_component_revision": "component-r1",
        "route_visit_id": "SIM-HISTORY-VISIT-001",
        "artifact": _artifact_ref(),
        "correlation_id": "corr-001",
        "causation_id": "cmd-001",
    }
    base.update(overrides)
    return CoreInspectionRequestCommand(**base)


def test_core_inspection_request_producer_emits_idempotent_outbox_event() -> None:
    conn = _FakeConn()
    producer = CoreInspectionRequestProducer(cast(Any, conn))
    _wire_repo(producer, conn)

    first = producer.request_inspection(_cmd(), occurred_at=NOW)
    assert first.event.event_type == "InspectionRequested"
    assert first.event.producer == "manufacturing-core"
    assert len(conn.outbox_rows) == 1
    expected_id = deterministic_inspection_outbox_id(
        "DEMO-WORLD", "req-001:component-r1"
    )
    assert first.outbox_id == expected_id

    # Replay with exact same payload is idempotent
    second = producer.request_inspection(_cmd(), occurred_at=NOW)
    assert second.outbox_id == first.outbox_id
    assert len(conn.outbox_rows) == 1

    # Conflicting payload with same idempotency_key fails closed
    with pytest.raises(InspectionRequestError, match="IDEMPOTENCY_CONFLICT"):
        producer.request_inspection(
            _cmd(inspection_run_id="IRUN-DIFFERENT"), occurred_at=NOW
        )


def test_core_inspection_request_rejects_held_lot_oracle_and_revision_drift() -> None:
    held_conn = _FakeConn(held=True)
    held_prod = CoreInspectionRequestProducer(cast(Any, held_conn))
    _wire_repo(held_prod, held_conn)
    with pytest.raises(InspectionRequestError, match="HOLD_ACTIVE"):
        held_prod.request_inspection(_cmd(), occurred_at=NOW)

    clean_conn = _FakeConn()
    clean_prod = CoreInspectionRequestProducer(cast(Any, clean_conn))
    _wire_repo(clean_prod, clean_conn)
    with pytest.raises(InspectionRequestError, match="ORACLE_ARTIFACT_FORBIDDEN"):
        clean_prod.request_inspection(
            _cmd(artifact=_artifact_ref(artifact_class="ORACLE")), occurred_at=NOW
        )
    with pytest.raises(InspectionRequestError, match="LOT_REVISION_MISMATCH"):
        clean_prod.request_inspection(_cmd(lot_revision="lot-stale"), occurred_at=NOW)
    with pytest.raises(InspectionRequestError, match="COMPONENT_REVISION_MISMATCH"):
        clean_prod.request_inspection(
            _cmd(serialized_component_revision="comp-stale"), occurred_at=NOW
        )
