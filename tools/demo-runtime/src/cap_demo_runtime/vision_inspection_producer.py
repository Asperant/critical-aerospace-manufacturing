"""Canonical Core-backed Vision ``InspectionRequested`` producer (CHG-153)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import zlib
from datetime import UTC, datetime

import psycopg
from cap_artifacts import ArtifactStore, S3Client, StoreConfig
from manufacturing_core.domain import Lot, SerializedComponent
from manufacturing_core.inspection_request import (
    CoreInspectionRequestCommand,
    CoreInspectionRequestProducer,
)
from manufacturing_core.outbox import OutboxRecord
from manufacturing_core.repository import CoreRepository
from psycopg.rows import DictRow, dict_row


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def _synthetic_inspection_png_bytes(seed_tag: str) -> bytes:
    """Create a deterministic non-Oracle synthetic 64x64 grayscale inspection PNG."""
    digest = hashlib.sha256(seed_tag.encode("utf-8")).digest()
    width, height = 64, 64
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            rows.append((96 + ((x * 7 + y * 13 + digest[(x + y) % 32]) % 64)) & 0xFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(rows)))
        + _png_chunk(b"IEND", b"")
    )


def produce_core_inspection_request(
    connection: psycopg.Connection[DictRow],
    artifact_store: ArtifactStore,
    *,
    world_id: str,
    simulation_run_id: str,
    branch_id: str,
    lot_id: str,
    serialized_component_id: str,
    route_visit_id: str | None = None,
    inspection_request_id: str | None = None,
    inspection_run_id: str | None = None,
    correlation_id: str | None = None,
    causation_id: str | None = None,
    now: datetime | None = None,
) -> OutboxRecord:
    """Store a non-Oracle synthetic inspection image and enqueue Core outbox event."""
    ts = (now or datetime.now(UTC)).astimezone(UTC)
    repo = CoreRepository(connection)
    lot = repo.get(Lot, lot_id)
    if lot is None:
        raise ValueError(f"canonical Lot {lot_id!r} not found in Core")
    component = repo.get(SerializedComponent, serialized_component_id)
    if component is None or component.lot_id != lot.id:
        raise ValueError(
            f"canonical SerializedComponent {serialized_component_id!r} not found on Lot {lot.id!r}"
        )

    resolved_visit = route_visit_id
    if resolved_visit is None:
        row = connection.execute(
            "SELECT v.id FROM core.route_visit v "
            "JOIN core.production_order o ON o.route_id = v.route_id "
            "WHERE o.id = %s ORDER BY v.position LIMIT 1",
            (lot.order_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"no canonical RouteVisit found for Lot {lot.id!r}")
        resolved_visit = str(row["id"])

    req_id = inspection_request_id or f"IR-{lot.id}-{component.id}-{resolved_visit}"
    run_id = inspection_run_id or f"IRUN-{simulation_run_id}"
    corr_id = correlation_id or f"corr-{req_id}"

    image_bytes = _synthetic_inspection_png_bytes(
        f"{world_id}:{simulation_run_id}:{branch_id}:{req_id}:{component.revision}"
    )
    artifact_ref = artifact_store.store(
        image_bytes,
        artifact_type="inspection_image",
        artifact_class="OPERATIONAL_EVIDENCE",
        retention_class="RC-B",
        content_type="image/png",
        format_version="png/1",
        logical_owner="manufacturing-core",
        producer={"service": "manufacturing-core", "version": "0.1.0"},
        classification="INTERNAL",
        context={
            "world_id": world_id,
            "simulation_run_id": simulation_run_id,
            "branch_id": branch_id,
        },
        provenance={
            "source_artifacts": [],
            "source_refs": [f"inspection_request:{req_id}"],
        },
    ).to_dict()

    producer = CoreInspectionRequestProducer(connection)
    return producer.request_inspection(
        CoreInspectionRequestCommand(
            idempotency_key=f"{req_id}:{component.revision}",
            world_id=world_id,
            simulation_run_id=simulation_run_id,
            branch_id=branch_id,
            inspection_request_id=req_id,
            inspection_run_id=run_id,
            lot_id=lot.id,
            lot_revision=lot.revision,
            serialized_component_id=component.id,
            serialized_component_revision=component.revision,
            route_visit_id=resolved_visit,
            artifact=artifact_ref,
            correlation_id=corr_id,
            causation_id=causation_id,
        ),
        occurred_at=ts,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--world-id", default=os.environ.get("CAP_WORLD_ID", "DEMO-WORLD")
    )
    parser.add_argument("--simulation-run-id", required=True)
    parser.add_argument("--branch-id", default="PRIMARY")
    parser.add_argument("--lot-id", required=True)
    parser.add_argument("--component-id", required=True)
    parser.add_argument("--route-visit-id", default=None)
    parser.add_argument("--inspection-request-id", default=None)
    parser.add_argument("--core-dsn", default=os.environ.get("CAP_CORE_DSN", ""))
    args = parser.parse_args(argv)
    if not args.core_dsn.strip():
        parser.error("CAP_CORE_DSN or --core-dsn is required")

    store = ArtifactStore(S3Client(StoreConfig.from_env(role="writer")))
    with (
        psycopg.Connection[DictRow].connect(
            args.core_dsn, row_factory=dict_row, connect_timeout=10
        ) as connection,
        connection.transaction(),
    ):
        record = produce_core_inspection_request(
            connection,
            store,
            world_id=args.world_id,
            simulation_run_id=args.simulation_run_id,
            branch_id=args.branch_id,
            lot_id=args.lot_id,
            serialized_component_id=args.component_id,
            route_visit_id=args.route_visit_id,
            inspection_request_id=args.inspection_request_id,
        )
    print(
        json.dumps(
            {
                "outbox_id": record.outbox_id,
                "event_id": record.event.event_id,
                "event_type": record.event.event_type,
                "subject": "inspection.requested.v1",
                "world_id": record.event.world_id,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
