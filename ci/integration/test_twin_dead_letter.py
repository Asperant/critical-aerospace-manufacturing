"""WP-EVT-004 / FR-EVT-010: the real Twin consumer quarantines poison deliveries.

Real Core outbox -> JetStream -> Twin projection, with the Twin consumer's own
`twin_consumer.dead_letter` table: unreadable and never-admissible deliveries are
recorded and ACKed, the worker keeps projecting, and a failing re-drive leaves the
entry quarantined. Reuses the disposable database fixture of the outbox test.
"""

# pyright: reportUnusedImport=false, reportMissingImports=false, reportUnknownArgumentType=false, reportUnknownMemberType=false, reportUnknownParameterType=false, reportUnknownVariableType=false, reportOptionalMemberAccess=false

from __future__ import annotations

import asyncio
import json
import os
import uuid
from contextlib import suppress

import nats
import pytest
from cap_event_consumer.consumer import DeliveryContext
from cap_event_consumer.dead_letter import DeadLetterQueue
from cap_event_consumer.jetstream import Binding, JetStreamConsumer
from cap_event_consumer.ledger import ProcessedMessageLedger
from manufacturing_core.outbox import OutboxRelay
from manufacturing_core.outbox_publisher import JetStreamOutboxPublisher
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import DeliverPolicy
from nats.js.errors import NotFoundError
from operational_twin.nats_consumer import build_consumer
from operational_twin.postgres_projection import PostgresProjectionStore
from operational_twin.projector import AdmissionError, ProjectionState, Projector
from test_core_outbox_twin import (  # noqa: F401 - fixture re-export
    OutboxTwinDatabase,
    connect_dict,
    core_hold_outbox_record,
    outbox_twin_dsn,
)

pytestmark = pytest.mark.integration


async def _quarantine_poison_and_keep_projecting(
    database: OutboxTwinDatabase, nats_url: str
) -> None:
    """WP-EVT-004 / FR-EVT-010 on the real Twin consumer and its own schema."""
    run_id = uuid.uuid4().hex[:10]
    record = core_hold_outbox_record(database.core_runtime_dsn, "7")
    nc = await nats.connect(nats_url, connect_timeout=10)
    js = nc.jetstream()
    stream = f"TWIN_DLQ_{run_id.upper()}"
    subject = f"cap.test.twin.dlq.{run_id}"
    durable = f"twin-dlq-test-{run_id}"
    stream_created = False
    subscription: JetStreamConsumer | None = None
    unprocessable_id = f"evt-unprocessable-{run_id}"
    try:
        await js.add_stream(name=stream, subjects=[subject])
        stream_created = True
        # 1) unreadable bytes, 2) identifiable but never admissible, 3) a real event.
        await js.publish(subject, b"\xff not an event")
        await js.publish(
            subject,
            json.dumps(
                {"envelope": {"event_id": unprocessable_id, "world_id": "X"}}
            ).encode(),
        )
        with connect_dict(database.core_runtime_dsn) as connection:
            publisher = JetStreamOutboxPublisher(js, stream, subject)
            assert (
                await OutboxRelay(connection).publish_pending_async(publisher, limit=1)
                == 1
            )
        scope = f"twin-dlq-test-{run_id}"
        consumer = build_consumer(
            ledger=ProcessedMessageLedger("twin_consumer"),
            scope=scope,
            connect=lambda: connect_dict(database.twin_runtime_dsn),
            projector=Projector(ProjectionState("OUTBOX-TEST-WORLD")),
            projection_store=PostgresProjectionStore(scope),
            expected_world_id="OUTBOX-TEST-WORLD",
        )
        consumer.dead_letters = DeadLetterQueue("twin_consumer")
        subscription = await JetStreamConsumer.bind(
            js,
            Binding(
                stream=stream,
                subject=subject,
                durable=durable,
                ack_wait=0.5,
                max_deliver=2,
                deliver_policy=DeliverPolicy.ALL,
            ),
            consumer,
            DeliveryContext(),
            ack_timeout=5,
        )
        outcomes: list[str] = []
        for _ in range(12):
            info = await js.consumer_info(stream, durable)
            if info.num_pending == 0 and info.num_ack_pending == 0:
                break
            try:
                outcomes.append((await subscription.receive_once(timeout=2)).value)
            except NatsTimeoutError:
                continue
            except Exception as error:  # transient failure, redelivered
                outcomes.append(type(error).__name__)
        # The worker never crash-loops: every delivery is settled.
        assert sorted(o for o in outcomes if o in ("processed", "quarantined")) == [
            "processed",
            "quarantined",
            "quarantined",
        ]
        info = await js.consumer_info(stream, durable)
        assert info.num_pending == 0 and info.num_ack_pending == 0

        with connect_dict(database.twin_runtime_dsn) as connection:
            letters = connection.execute(
                "SELECT event_id, failure_type, attempt_count, status "
                "FROM twin_consumer.dead_letter WHERE consumer_scope=%s "
                "ORDER BY dead_letter_id",
                (scope,),
            ).fetchall()
            health = DeadLetterQueue("twin_consumer").health(connection, scope)
            applied = connection.execute(
                "SELECT event_id FROM twin.applied_event WHERE consumer_scope=%s",
                (scope,),
            ).fetchall()
        assert [(row["event_id"], row["failure_type"]) for row in letters] == [
            (None, "POISON"),
            (unprocessable_id, "RETRY_EXHAUSTED"),
        ]
        assert letters[1]["attempt_count"] == 2
        assert all(row["status"] == "QUARANTINED" for row in letters)
        assert health["status"] == "ALERT" and health["depth"] == 2
        assert [row["event_id"] for row in applied] == [record.event.event_id]

        # Re-drive of a still-unprocessable event keeps it quarantined.
        with connect_dict(database.twin_runtime_dsn) as connection:
            dead_letter_id = connection.execute(
                "SELECT dead_letter_id FROM twin_consumer.dead_letter "
                "WHERE consumer_scope=%s AND event_id=%s",
                (scope, unprocessable_id),
            ).fetchone()
        assert dead_letter_id is not None
        with pytest.raises(AdmissionError):
            consumer.redrive(dead_letter_id["dead_letter_id"], initiator="ci-operator")
        with connect_dict(database.twin_runtime_dsn) as connection:
            assert (
                DeadLetterQueue("twin_consumer").health(connection, scope)["depth"] == 2
            )
    finally:
        if subscription is not None:
            await subscription.close()
        with suppress(NotFoundError):
            await js.delete_consumer(stream, durable)
        if stream_created:
            await js.delete_stream(stream)
        await nc.drain()


def test_real_twin_consumer_quarantines_poison_and_keeps_projecting(
    outbox_twin_dsn: OutboxTwinDatabase,  # noqa: F811 - imported pytest fixture
) -> None:
    nats_url = os.environ.get("CI_NATS_URL")
    if not nats_url:
        pytest.fail("CI_NATS_URL is required for real JetStream acceptance")
    asyncio.run(_quarantine_poison_and_keep_projecting(outbox_twin_dsn, nats_url))
