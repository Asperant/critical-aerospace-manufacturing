"""WP-VIS-001 Core->Relay->Vision inspection.requested.v1 compatibility tests."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from cap_artifacts import ArtifactStore, S3Client
from cap_contracts.envelope import EventEnvelope
from cap_demo_runtime.config import Settings
from cap_demo_runtime.relay import _publisher_for_record
from cap_demo_runtime.vision_inspection_producer import produce_core_inspection_request
from manufacturing_core.outbox_publisher import JetStreamOutboxPublisher
from psycopg.pq import TransactionStatus
from vision_service.pipeline import decode_image
from vision_service.request import parse_request

NOW = datetime(2026, 12, 23, 3, 25, tzinfo=UTC)


class _MemS3:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(
        self,
        bucket: str,
        key: str,
        body: bytes,
        content_type: str = "application/octet-stream",
        checksum: str = "",
    ) -> None:
        del content_type, checksum
        self.objects[(bucket, key)] = body

    def get_object(self, bucket: str, key: str) -> bytes:
        return self.objects[(bucket, key)]

    def list_keys(self, bucket: str, prefix: str) -> list[str]:
        return [
            key for b, key in self.objects if b == bucket and key.startswith(prefix)
        ]


class _Cur:
    def __init__(self, row: Any) -> None:
        self._row = row

    def fetchone(self) -> Any:
        return self._row


class _FakeCoreConn:
    def __init__(self) -> None:
        self.info: Any = SimpleNamespace(transaction_status=TransactionStatus.INTRANS)
        self.outbox: dict[str, Any] = {}

    def execute(self, sql_text: Any, params: tuple[Any, ...] = ()) -> _Cur:
        text = repr(sql_text) if not isinstance(sql_text, str) else sql_text
        if "Identifier('lot')" in text or "FROM core.lot WHERE" in text:
            return _Cur(
                {
                    "id": "SIM-HISTORY-LOT-001",
                    "revision": "lot-r1",
                    "order_id": "SIM-HISTORY-ORDER-001",
                }
            )
        if (
            "Identifier('serialized_component')" in text
            or "FROM core.serialized_component WHERE" in text
        ):
            return _Cur(
                {
                    "id": "SIM-HISTORY-COMPONENT-001",
                    "revision": "component-r1",
                    "lot_id": "SIM-HISTORY-LOT-001",
                }
            )
        if "FROM core.route_visit" in text:
            return _Cur({"id": "SIM-HISTORY-VISIT-001"})
        if "FROM core.material_hold" in text:
            return _Cur(None)
        if "SELECT outbox_id, event" in text:
            return _Cur(self.outbox.get(str(params[0])))
        if "INSERT INTO core.outbox" in text:
            self.outbox[str(params[0])] = {
                "outbox_id": str(params[0]),
                "event": params[1].obj if hasattr(params[1], "obj") else params[1],
                "created_at": params[3],
                "attempt_count": 0,
                "last_error": None,
                "publication_status": "PENDING",
            }
            return _Cur(None)
        return _Cur(None)


def test_produced_inspection_request_parses_with_vision_worker_and_decodes_png(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s3 = _MemS3()
    store = ArtifactStore(cast(S3Client, s3))
    conn = _FakeCoreConn()
    record = produce_core_inspection_request(
        cast(Any, conn),
        store,
        world_id="DEMO-WORLD",
        simulation_run_id="simrun-001",
        branch_id="PRIMARY",
        lot_id="SIM-HISTORY-LOT-001",
        serialized_component_id="SIM-HISTORY-COMPONENT-001",
        now=NOW,
    )
    assert len(s3.objects) == 1
    dumped = record.event.model_dump(mode="json")
    payload = dumped.pop("payload")
    envelope = EventEnvelope.from_mapping(dumped)
    assert envelope.event_type == "InspectionRequested"
    assert envelope.producer == "manufacturing-core"

    # Exact VisionWorker parser check
    work = parse_request(payload)
    assert work.subject.serialized_component_id == "SIM-HISTORY-COMPONENT-001"
    loaded_bytes = store.read(work.artifact)
    image = decode_image(loaded_bytes, "image/png")
    assert image.shape == (64, 64, 1)

    # Verify Settings + Relay routing to inspection.requested.v1
    monkeypatch.setenv("CAP_PG_PASSWORD", "pw")
    monkeypatch.setenv("CAP_ENABLE_INSPECTION_RELAY", "1")
    settings = Settings.from_env()
    assert settings.enable_inspection_relay is True
    assert settings.inspection_subject == "inspection.requested.v1"

    default_pub = JetStreamOutboxPublisher(
        cast(Any, object()), "CAP_EVENTS", "cap.core.events"
    )
    insp_pub = JetStreamOutboxPublisher(
        cast(Any, object()), settings.inspection_stream, settings.inspection_subject
    )
    selected = _publisher_for_record(
        record, default_publisher=default_pub, inspection_publisher=insp_pub
    )
    assert selected.subject == "inspection.requested.v1"
    assert selected.stream == "CAP_VISION_REQUESTS"

    with pytest.raises(RuntimeError, match="CAP_ENABLE_INSPECTION_RELAY=1"):
        _publisher_for_record(
            record, default_publisher=default_pub, inspection_publisher=None
        )
