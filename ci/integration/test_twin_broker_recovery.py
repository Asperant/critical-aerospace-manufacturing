"""Real JetStream broker restart and durable Twin projection recovery."""

# pyright: reportMissingImports=false, reportUnknownArgumentType=false, reportUnknownMemberType=false, reportUnknownParameterType=false, reportUnknownVariableType=false, reportOptionalMemberAccess=false

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any, cast

import nats
import psycopg
import pytest
from cap_event_consumer.consumer import DeliveryContext
from cap_event_consumer.jetstream import Binding, JetStreamConsumer
from cap_event_consumer.ledger import Outcome, ProcessedMessageLedger
from manufacturing_core.outbox_publisher import JetStreamOutboxPublisher
from nats.aio.client import Client as NatsClient
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import DeliverPolicy
from nats.js.errors import NotFoundError
from operational_twin.freshness import ProjectionFreshnessMonitor
from operational_twin.nats_consumer import build_consumer
from operational_twin.postgres_projection import PostgresProjectionStore
from operational_twin.projector import ProjectionState, Projector
from psycopg.rows import DictRow, dict_row

from ci.integration.test_core_outbox_twin import (
    OutboxTwinDatabase,
    core_hold_outbox_record,
)

pytest_plugins = ("ci.integration.test_core_outbox_twin",)
pytestmark = pytest.mark.integration


def connect_dict(dsn: str) -> psycopg.Connection[DictRow]:
    return cast(
        psycopg.Connection[DictRow],
        psycopg.connect(dsn, row_factory=cast(Any, dict_row)),
    )


def test_real_jetstream_interruption_recovers_twin_backlog(
    outbox_twin_dsn: OutboxTwinDatabase,
) -> None:
    """Restart a disposable broker and verify durable Twin recovery end to end."""

    asyncio.run(_interrupt_and_recover_twin(outbox_twin_dsn))


async def _connect_to_nats(
    url: str,
    *,
    disconnected_cb: Callable[[], Awaitable[None]],
    reconnected_cb: Callable[[], Awaitable[None]],
) -> NatsClient:
    return await nats.connect(
        url,
        connect_timeout=5,
        max_reconnect_attempts=-1,
        disconnected_cb=disconnected_cb,
        reconnected_cb=reconnected_cb,
        reconnect_time_wait=0.2,
    )


async def _interrupt_and_recover_twin(database: OutboxTwinDatabase) -> None:
    """Exercise actual NATS process loss while JetStream retains durable work."""

    name = f"cap-twin002-recovery-{uuid.uuid4().hex[:12]}"
    image = os.environ.get("CI_NATS_IMAGE", "nats:2.10.22-alpine")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    subprocess.run(
        [
            "docker",
            "run",
            "--detach",
            "--name",
            name,
            "--publish",
            f"127.0.0.1:{port}:4222",
            image,
            "-js",
            "-sd",
            "/data",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    nc: NatsClient | None = None
    subscription: JetStreamConsumer | None = None
    stream_created = False
    stream = f"TWIN_RECOVERY_{uuid.uuid4().hex[:10].upper()}"
    durable = f"twin-recovery-{uuid.uuid4().hex[:10]}"
    scope = durable
    subject = f"cap.twin.recovery.{uuid.uuid4().hex[:10]}"
    disconnected = asyncio.Event()
    reconnected = asyncio.Event()
    try:
        nats_url = f"nats://127.0.0.1:{port}"

        async def on_disconnect() -> None:
            disconnected.set()

        async def on_reconnect() -> None:
            reconnected.set()

        nc = await _connect_to_nats(
            nats_url,
            disconnected_cb=on_disconnect,
            reconnected_cb=on_reconnect,
        )
        js = nc.jetstream()
        await js.add_stream(name=stream, subjects=[subject])
        stream_created = True

        publisher = JetStreamOutboxPublisher(js, stream, subject)
        baseline_record = core_hold_outbox_record(database.core_runtime_dsn, "8")
        await publisher.publish(baseline_record)

        store = PostgresProjectionStore(scope)
        projector = Projector(ProjectionState("OUTBOX-TEST-WORLD"))
        freshness = ProjectionFreshnessMonitor(
            connect=lambda: connect_dict(database.twin_runtime_dsn),
            projection_store=store,
            projector=projector,
        )
        consumer = build_consumer(
            ledger=ProcessedMessageLedger("twin_consumer"),
            scope=scope,
            connect=lambda: connect_dict(database.twin_runtime_dsn),
            projector=projector,
            projection_store=store,
            expected_world_id="OUTBOX-TEST-WORLD",
            freshness_is_degraded=freshness.is_degraded,
        )
        subscription = await JetStreamConsumer.bind(
            js,
            Binding(
                stream=stream,
                subject=subject,
                durable=durable,
                ack_wait=2,
                max_deliver=10,
                deliver_policy=DeliverPolicy.ALL,
            ),
            consumer,
            DeliveryContext(),
            ack_timeout=5,
        )

        def persisted_freshness() -> str:
            with (
                connect_dict(database.twin_runtime_dsn) as connection,
                connection.transaction(),
            ):
                return store.restore_projector(
                    connection, world_id="OUTBOX-TEST-WORLD"
                ).health()["freshness"]

        assert await subscription.receive_once(timeout=10) is Outcome.PROCESSED
        info = await js.consumer_info(stream, durable)
        assert info.num_pending == 0
        assert info.num_ack_pending == 0
        freshness.observe(
            connected=nc.is_connected,
            pending=info.num_pending,
            ack_pending=info.num_ack_pending,
        )
        assert persisted_freshness() == "FRESH"

        records = (
            core_hold_outbox_record(database.core_runtime_dsn, "9"),
            core_hold_outbox_record(database.core_runtime_dsn, "10"),
        )
        for record in records:
            await publisher.publish(record)
        info = await js.consumer_info(stream, durable)
        assert info.num_pending == 2
        freshness.observe(
            connected=nc.is_connected,
            pending=info.num_pending,
            ack_pending=info.num_ack_pending,
        )
        assert persisted_freshness() == "DEGRADED"

        subprocess.run(
            ["docker", "kill", name],
            check=True,
            capture_output=True,
            text=True,
            timeout=45,
        )
        await asyncio.wait_for(disconnected.wait(), timeout=15)
        freshness.observe(connected=False)
        assert persisted_freshness() == "DEGRADED"

        subprocess.run(
            ["docker", "start", name],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        await asyncio.wait_for(reconnected.wait(), timeout=30)
        assert nc.is_connected
        info = await js.consumer_info(stream, durable)
        assert info.num_pending == 2
        freshness.observe(
            connected=nc.is_connected,
            pending=info.num_pending,
            ack_pending=info.num_ack_pending,
        )
        assert persisted_freshness() == "DEGRADED"

        async def observe_drain() -> None:
            deadline = asyncio.get_running_loop().time() + 30
            deliveries = 0
            while True:
                info = await js.consumer_info(stream, durable)
                freshness.observe(
                    connected=nc.is_connected,
                    pending=info.num_pending,
                    ack_pending=info.num_ack_pending,
                )
                persisted = persisted_freshness()
                drained = info.num_pending == 0 and info.num_ack_pending == 0
                assert persisted == ("FRESH" if drained else "DEGRADED")
                if drained:
                    return
                if asyncio.get_running_loop().time() >= deadline:
                    raise AssertionError(
                        "JetStream recovery backlog did not drain: "
                        f"pending={info.num_pending}, "
                        f"ack_pending={info.num_ack_pending}"
                    )
                timeout = min(
                    5,
                    deadline - asyncio.get_running_loop().time(),
                )
                try:
                    outcome = await subscription.receive_once(timeout=timeout)
                except NatsTimeoutError:
                    continue
                assert outcome in {Outcome.PROCESSED, Outcome.DUPLICATE}
                deliveries += 1
                assert deliveries <= 10, "unexpected JetStream redelivery volume"

        await observe_drain()

        with connect_dict(database.admin_dsn) as connection:
            applied = connection.execute(
                "SELECT count(*) AS applied_count FROM twin.applied_event "
                "WHERE consumer_scope = %s",
                (scope,),
            ).fetchone()
            entities = connection.execute(
                "SELECT count(*) AS entity_count FROM twin.projection_entity "
                "WHERE world_id = %s",
                ("OUTBOX-TEST-WORLD",),
            ).fetchone()
        assert applied is not None and applied["applied_count"] == 3
        assert entities is not None and entities["entity_count"] == 3
    finally:
        if subscription is not None:
            await subscription.close()
        if nc is not None:
            if nc.is_connected:
                with suppress(Exception):
                    js = nc.jetstream()
                    with suppress(NotFoundError):
                        await js.delete_consumer(stream, durable)
                    if stream_created:
                        with suppress(NotFoundError):
                            await js.delete_stream(stream)
                with suppress(Exception):
                    await nc.drain()
            else:
                await nc.close()
        subprocess.run(
            ["docker", "rm", "--force", name],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
