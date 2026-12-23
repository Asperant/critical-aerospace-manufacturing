from __future__ import annotations

import asyncio
from contextlib import suppress
from pathlib import Path
from typing import Any

import nats
import psycopg
from manufacturing_core.observability import configure_core_telemetry
from manufacturing_core.outbox import OutboxRepository
from manufacturing_core.outbox_publisher import JetStreamOutboxPublisher
from psycopg.rows import DictRow, dict_row

from .config import Settings


async def _ensure_named_stream(js: Any, stream: str, subject: str) -> None:
    try:
        info = await js.stream_info(stream)
        if subject not in info.config.subjects:
            raise RuntimeError(
                f"existing event stream {stream} does not bind approved subject {subject}"
            )
    except Exception as exc:
        if exc.__class__.__name__ != "NotFoundError":
            raise
        await js.add_stream(name=stream, subjects=[subject])


async def _ensure_stream(js: Any, settings: Settings) -> None:
    await _ensure_named_stream(js, settings.stream, settings.subject)
    if settings.enable_inspection_relay:
        await _ensure_named_stream(
            js, settings.inspection_stream, settings.inspection_subject
        )


def _publisher_for_record(
    record: Any,
    *,
    default_publisher: JetStreamOutboxPublisher,
    inspection_publisher: JetStreamOutboxPublisher | None,
) -> JetStreamOutboxPublisher:
    if getattr(record.event, "event_type", None) == "InspectionRequested":
        if inspection_publisher is None:
            raise RuntimeError(
                "InspectionRequested outbox event requires CAP_ENABLE_INSPECTION_RELAY=1"
            )
        return inspection_publisher
    return default_publisher


async def run() -> None:
    settings = Settings.from_env()
    telemetry = configure_core_telemetry()
    nc = None
    try:
        nc = await nats.connect(settings.nats_url)
        js = nc.jetstream()
        await _ensure_stream(js, settings)
        publisher = JetStreamOutboxPublisher(js, settings.stream, settings.subject)
        inspection_publisher = (
            JetStreamOutboxPublisher(
                js, settings.inspection_stream, settings.inspection_subject
            )
            if settings.enable_inspection_relay
            else None
        )
        Path("/tmp/cap-demo-relay.ready").touch()
        while True:
            with psycopg.Connection[DictRow].connect(
                settings.pg_dsn, row_factory=dict_row, connect_timeout=10
            ) as connection:
                with connection.transaction():
                    records = OutboxRepository(connection).pending(limit=25)
                for record in records:
                    try:
                        target = _publisher_for_record(
                            record,
                            default_publisher=publisher,
                            inspection_publisher=inspection_publisher,
                        )
                        await target.publish(record)
                    except Exception as error:
                        with connection.transaction():
                            OutboxRepository(connection).mark_failed(
                                record.outbox_id,
                                f"JetStream publication failed ({type(error).__name__})",
                            )
                    else:
                        with connection.transaction():
                            OutboxRepository(connection).mark_published(
                                record.outbox_id
                            )
            await asyncio.sleep(0.25)
    finally:
        try:
            if nc is not None:
                await nc.drain()
        finally:
            telemetry.shutdown()


if __name__ == "__main__":
    with suppress(KeyboardInterrupt):
        asyncio.run(run())
