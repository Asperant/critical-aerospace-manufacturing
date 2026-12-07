from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import nats
import psycopg
from cap_event_consumer.consumer import DeliveryContext
from cap_event_consumer.jetstream import Binding, JetStreamConsumer
from cap_event_consumer.ledger import ProcessedMessageLedger
from cap_observability.telemetry import configure
from nats.errors import Error as NatsError
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import DeliverPolicy
from opentelemetry import metrics
from opentelemetry.metrics import Observation
from operational_twin.freshness import ProjectionFreshnessMonitor
from operational_twin.nats_consumer import build_consumer
from operational_twin.postgres_projection import PostgresProjectionStore
from operational_twin.projector import ProjectionState, Projector
from psycopg.rows import DictRow, dict_row

from .config import Settings


def _connect(settings: Settings) -> psycopg.Connection[DictRow]:
    return psycopg.Connection[DictRow].connect(
        settings.pg_dsn, row_factory=dict_row, connect_timeout=10
    )


async def run() -> None:
    settings = Settings.from_env()
    telemetry = configure("digital-twin-service", "0.1.0")

    def connect() -> psycopg.Connection[Any]:
        return _connect(settings)

    projection_store = PostgresProjectionStore(settings.consumer_scope)
    projector = Projector(ProjectionState(settings.world_id, settings.branch_id))
    freshness = ProjectionFreshnessMonitor(
        connect=connect,
        projection_store=projection_store,
        projector=projector,
    )
    metrics.get_meter("digital-twin-service").create_observable_gauge(
        "twin_event_lag",
        callbacks=[lambda _options: [Observation(freshness.event_lag)]],
        unit="{event}",
        description="Pending and unacknowledged JetStream events for the Twin durable",
    )

    async def on_disconnected() -> None:
        await asyncio.to_thread(freshness.observe, connected=False)

    nc = await nats.connect(settings.nats_url, disconnected_cb=on_disconnected)
    js = nc.jetstream()
    consumer = build_consumer(
        ledger=ProcessedMessageLedger("twin_consumer"),
        scope=settings.consumer_scope,
        connect=connect,
        projector=projector,
        projection_store=projection_store,
        expected_world_id=settings.world_id,
        expected_branch_id=settings.branch_id,
        freshness_is_degraded=freshness.is_degraded,
    )
    subscription = await JetStreamConsumer.bind(
        js,
        Binding(
            stream=settings.stream,
            subject=settings.subject,
            durable=settings.durable,
            ack_wait=30,
            max_deliver=10,
            deliver_policy=DeliverPolicy.ALL,
        ),
        consumer,
        DeliveryContext(),
        ack_timeout=5,
    )

    async def observe_freshness() -> None:
        if not nc.is_connected:
            await asyncio.to_thread(freshness.observe, connected=False)
            return
        info = await js.consumer_info(settings.stream, settings.durable)
        await asyncio.to_thread(
            freshness.observe,
            connected=True,
            pending=info.num_pending,
            ack_pending=info.num_ack_pending,
        )

    try:
        await observe_freshness()
        Path("/tmp/cap-demo-twin.ready").touch()
        while True:
            try:
                await subscription.receive_once(timeout=5)
            except NatsTimeoutError:
                pass
            except NatsError:
                if not nc.is_connected:
                    await asyncio.to_thread(freshness.observe, connected=False)
                    await asyncio.sleep(0.25)
                    continue
                raise
            try:
                await observe_freshness()
            except NatsError:
                if not nc.is_connected:
                    await asyncio.to_thread(freshness.observe, connected=False)
                    await asyncio.sleep(0.25)
                    continue
                raise
    finally:
        await subscription.close()
        await nc.drain()
        telemetry.shutdown()


if __name__ == "__main__":
    asyncio.run(run())
