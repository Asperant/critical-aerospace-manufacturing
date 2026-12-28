"""TEST-EVT-REPLAY-DLQ: quarantine, re-drive and ReplayRun on real PostgreSQL + JetStream.

FR-EVT-010: poison and retry-exhausted deliveries are recorded before their ACK,
are observable and re-drivable without a duplicate effect; nothing is dropped.
FR-EVT-009: replay runs only under a RUNNING ReplayRun for its World, into an
isolated target ledger, and a repeated replay applies no effect twice.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import replace

import nats
import psycopg
import pytest
from cap_event_consumer.consumer import AdmissionError, DeliveryContext
from cap_event_consumer.dead_letter import DeadLetterQueue, FailureType
from cap_event_consumer.jetstream import Binding, JetStreamConsumer
from cap_event_consumer.ledger import Outcome
from cap_event_consumer.replay import ReplayRegistry, ReplayRun, replay_range
from conftest import Database
from nats.js.api import DeliverPolicy, StorageType
from nats.js.client import JetStreamContext
from psycopg.rows import DictRow, dict_row
from test_jetstream import url
from worker_support import make_consumer

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def clean(database: Database) -> Iterator[None]:
    yield
    with psycopg.connect(database.admin_dsn) as conn:
        conn.execute(
            "TRUNCATE consumer.effect, consumer.processed_message, "
            "consumer.dead_letter, consumer.replay_run"
        )


def effects(database: Database) -> list[str]:
    with psycopg.connect(database.runtime_dsn) as conn:
        return [
            row[0]
            for row in conn.execute(
                "SELECT event_id FROM consumer.effect ORDER BY event_id"
            )
        ]


def dead_letters(database: Database) -> list[DictRow]:
    with psycopg.Connection[DictRow].connect(
        database.runtime_dsn, row_factory=dict_row
    ) as conn:
        return conn.execute(
            "SELECT * FROM consumer.dead_letter ORDER BY dead_letter_id"
        ).fetchall()


@asynccontextmanager
async def broker(
    max_deliver: int = 3,
) -> AsyncIterator[tuple[JetStreamContext, Binding]]:
    nc = await nats.connect(url())
    js = nc.jetstream()
    identity = uuid.uuid4().hex
    binding = Binding(
        "EVT_DLQ_" + identity,
        "evt.dlq." + identity,
        "dlq-durable",
        0.3,
        max_deliver,
        DeliverPolicy.ALL,
    )
    await js.add_stream(
        name=binding.stream, subjects=[binding.subject], storage=StorageType.FILE
    )
    try:
        yield js, binding
    finally:
        await js.delete_stream(binding.stream)
        await nc.close()


async def bind(
    js: JetStreamContext, binding: Binding, database: Database, *, quarantine: bool
) -> JetStreamConsumer:
    return await JetStreamConsumer.bind(
        js,
        binding,
        make_consumer(database.runtime_dsn, quarantine=quarantine),
        DeliveryContext(),
        ack_timeout=2,
    )


async def ack_pending(js: JetStreamContext, binding: Binding) -> int:
    info = await js.consumer_info(binding.stream, binding.durable)
    return (info.num_ack_pending or 0) + (info.num_pending or 0)


def test_poison_is_quarantined_before_ack_with_original_bytes(
    database: Database,
) -> None:
    async def run() -> None:
        async with broker() as (js, binding):
            consumer = await bind(js, binding, database, quarantine=True)
            await js.publish(binding.subject, b"{not json")
            assert await consumer.receive_once(timeout=3) is Outcome.QUARANTINED
            assert await ack_pending(js, binding) == 0
            [row] = dead_letters(database)
            assert row["failure_type"] == "POISON"
            assert row["event_id"] is None
            assert bytes(row["payload"]) == b"{not json"
            assert row["attempt_count"] == 1 and row["status"] == "QUARANTINED"
            assert row["failure_summary"].startswith("JSONDecodeError")
            assert effects(database) == []
            assert consumer.consumer.health()["delivery_counts"] == {
                "failed": 1,
                "quarantined": 1,
            }
            await consumer.close()

    asyncio.run(run())


def test_transient_failure_is_retried_then_quarantined_on_final_delivery(
    database: Database,
) -> None:
    async def run() -> None:
        async with broker(max_deliver=3) as (js, binding):
            consumer = await bind(js, binding, database, quarantine=True)
            payload = json.dumps({"event_id": "stuck", "fail": True}).encode()
            await js.publish(binding.subject, payload)
            for _ in range(2):
                with pytest.raises(RuntimeError):
                    await consumer.receive_once(timeout=3)
                assert dead_letters(database) == []
            assert await consumer.receive_once(timeout=3) is Outcome.QUARANTINED
            assert await ack_pending(js, binding) == 0
            [row] = dead_letters(database)
            assert (row["failure_type"], row["event_id"], row["attempt_count"]) == (
                "RETRY_EXHAUSTED",
                "stuck",
                3,
            )
            assert effects(database) == []
            with psycopg.Connection[DictRow].connect(
                database.runtime_dsn, row_factory=dict_row
            ) as conn:
                health = DeadLetterQueue("consumer").health(conn, "test/live")
            assert health["status"] == "ALERT" and health["depth"] == 1
            assert health["by_failure_type"] == {"RETRY_EXHAUSTED": 1}
            assert isinstance(health["oldest_age_seconds"], float)
            await consumer.close()

    asyncio.run(run())


def test_without_a_dead_letter_queue_the_final_failure_stays_unacked(
    database: Database,
) -> None:
    async def run() -> None:
        async with broker(max_deliver=1) as (js, binding):
            consumer = await bind(js, binding, database, quarantine=False)
            await js.publish(binding.subject, b"{not json")
            with pytest.raises(json.JSONDecodeError):
                await consumer.receive_once(timeout=3)
            assert dead_letters(database) == []
            await consumer.close()

    asyncio.run(run())


def test_quarantine_write_failure_never_acks(database: Database) -> None:
    async def run() -> None:
        async with broker() as (js, binding):
            consumer = await bind(js, binding, database, quarantine=True)
            consumer.consumer.dead_letters = DeadLetterQueue("missing_schema")
            await js.publish(binding.subject, b"{not json")
            with pytest.raises(psycopg.errors.UndefinedTable):
                await consumer.receive_once(timeout=3)
            info = await js.consumer_info(binding.stream, binding.durable)
            assert info.num_ack_pending == 1  # NAKed: redelivered, never lost
            assert (
                consumer.consumer._counts["quarantine_failed"] == 1  # noqa: SLF001
            )
            await consumer.close()

    asyncio.run(run())


def test_redrive_after_repair_applies_once_and_keeps_event_identity(
    database: Database,
) -> None:
    async def run() -> int:
        async with broker(max_deliver=1) as (js, binding):
            consumer = await bind(js, binding, database, quarantine=True)
            await js.publish(
                binding.subject,
                json.dumps({"event_id": "fixable", "fail": True}).encode(),
            )
            assert await consumer.receive_once(timeout=3) is Outcome.QUARANTINED
            await consumer.close()
        [row] = dead_letters(database)
        return int(row["dead_letter_id"])

    dead_letter_id = asyncio.run(run())
    # Still broken: re-drive fails and the entry stays quarantined.
    broken = make_consumer(database.runtime_dsn, quarantine=True)
    with pytest.raises(RuntimeError):
        broken.redrive(dead_letter_id, initiator="operator-a")
    assert dead_letters(database)[0]["status"] == "QUARANTINED"
    assert effects(database) == []

    repaired = make_consumer(database.runtime_dsn, quarantine=True)
    original = repaired.effect

    def fixed(
        conn: psycopg.Connection[DictRow], event: object, context: object
    ) -> None:
        body = dict(event.body)  # type: ignore[attr-defined]
        body.pop("fail", None)
        original(conn, replace(event, body=body), context)  # type: ignore[arg-type]

    repaired.effect = fixed
    assert repaired.redrive(dead_letter_id, initiator="operator-a") is Outcome.PROCESSED
    [row] = dead_letters(database)
    assert (row["status"], row["resolution"], row["resolved_by"]) == (
        "REDRIVEN",
        "processed",
        "operator-a",
    )
    assert effects(database) == ["fixable"]
    with pytest.raises(ValueError, match="not quarantined"):
        repaired.redrive(dead_letter_id, initiator="operator-a")
    assert effects(database) == ["fixable"]


def test_redrive_of_an_already_processed_event_is_a_duplicate(
    database: Database,
) -> None:
    consumer = make_consumer(database.runtime_dsn, quarantine=True)
    with (
        psycopg.Connection[DictRow].connect(
            database.runtime_dsn, row_factory=dict_row
        ) as conn,
        conn.transaction(),
    ):
        conn.execute(
            "INSERT INTO consumer.processed_message VALUES ('test/live', 'done')"
        )
        conn.execute("INSERT INTO consumer.effect VALUES ('done')")
        dead_letter_id = DeadLetterQueue("consumer").record(
            conn,
            consumer_scope="test/live",
            payload=b'{"event_id":"done"}',
            event_id="done",
            failure_type=FailureType.RETRY_EXHAUSTED,
            summary="RuntimeError: earlier outage",
            attempt=10,
        )
    assert consumer.redrive(dead_letter_id, initiator="operator-b") is Outcome.DUPLICATE
    assert dead_letters(database)[0]["resolution"] == "duplicate"
    assert effects(database) == ["done"]


def connect_runtime(database: Database):  # noqa: ANN201 - test factory
    def connect() -> psycopg.Connection[DictRow]:
        return psycopg.Connection[DictRow].connect(
            database.runtime_dsn, row_factory=dict_row
        )

    return connect


def test_replay_run_rebuilds_an_isolated_target_without_duplicate_effects(
    database: Database,
) -> None:
    async def run() -> None:
        async with broker() as (js, binding):
            for event_id in ("a", "b", "c"):
                await js.publish(
                    binding.subject,
                    json.dumps({"event_id": event_id, "world_id": "W1"}).encode(),
                )
            live = await bind(js, binding, database, quarantine=True)
            for _ in range(3):
                assert await live.receive_once(timeout=3) is Outcome.PROCESSED
            await live.close()
            assert effects(database) == ["a", "b", "c"]

            shadow = make_consumer(database.runtime_dsn, "test/shadow", replay=True)
            registry = ReplayRegistry("consumer")
            spec = ReplayRun(
                "replay-1",
                "test/shadow",
                "shadow-test",
                binding.stream,
                binding.subject,
                1,
                3,
                "W1",
                "PRIMARY",
                "operator-a",
                "shadow projection rebuild",
            )
            first = await replay_range(
                js,
                consumer=shadow,
                registry=registry,
                connect=connect_runtime(database),
                run=spec,
            )
            assert (
                first["status"],
                first["processed_count"],
                first["duplicate_count"],
            ) == (
                "COMPLETED",
                3,
                0,
            )
            # The live ledger is untouched; the target has its own ledger scope.
            with psycopg.connect(database.runtime_dsn) as conn:
                scopes = conn.execute(
                    "SELECT consumer_scope, count(*) FROM consumer.processed_message "
                    "GROUP BY consumer_scope ORDER BY 1"
                ).fetchall()
            assert scopes == [
                ("test/live", 3),
                ("test/shadow#replay@shadow-test", 3),
            ]
            second = await replay_range(
                js,
                consumer=shadow,
                registry=registry,
                connect=connect_runtime(database),
                run=replace(spec, replay_id="replay-2"),
            )
            assert (second["processed_count"], second["duplicate_count"]) == (0, 3)
            assert effects(database) == ["a", "a", "b", "b", "c", "c"]
            # A finished run admits nothing further.
            context = DeliveryContext(
                replay=True, replay_id="replay-1", target="shadow-test"
            )

            class Late:
                data = json.dumps({"event_id": "late", "world_id": "W1"}).encode()

                async def ack(self) -> None:
                    raise AssertionError("must not ACK")

                async def nak(self) -> None:
                    return None

            with pytest.raises(AdmissionError, match="RUNNING ReplayRun"):
                await shadow.handle(Late(), context)

    asyncio.run(run())


def test_replay_refuses_another_world_and_fails_the_run(database: Database) -> None:
    async def run() -> None:
        async with broker() as (js, binding):
            await js.publish(binding.subject, b'{"event_id":"w1","world_id":"W1"}')
            await js.publish(binding.subject, b'{"event_id":"w2","world_id":"W2"}')
            shadow = make_consumer(database.runtime_dsn, "test/shadow", replay=True)
            registry = ReplayRegistry("consumer")
            spec = ReplayRun(
                "replay-world",
                "test/shadow",
                "shadow-test",
                binding.stream,
                binding.subject,
                1,
                2,
                "W1",
                "PRIMARY",
                "operator-a",
                "world guard",
            )
            with pytest.raises(AdmissionError, match="another World"):
                await replay_range(
                    js,
                    consumer=shadow,
                    registry=registry,
                    connect=connect_runtime(database),
                    run=spec,
                )
            with psycopg.Connection[DictRow].connect(
                database.runtime_dsn, row_factory=dict_row
            ) as conn:
                row = registry.get(conn, "replay-world")
            assert row is not None
            assert (row["status"], row["processed_count"]) == ("FAILED", 1)
            assert "another World" in row["failure_summary"]
            assert dead_letters(database) == []  # replay failures are never quarantined

    asyncio.run(run())


def test_replay_of_an_unretained_range_fails_explicitly(database: Database) -> None:
    async def run() -> None:
        async with broker() as (js, binding):
            await js.publish(binding.subject, b'{"event_id":"only","world_id":"W1"}')
            shadow = make_consumer(database.runtime_dsn, "test/shadow", replay=True)
            spec = ReplayRun(
                "replay-gap",
                "test/shadow",
                "shadow-test",
                binding.stream,
                binding.subject,
                1,
                5,
                "W1",
                "PRIMARY",
                "operator-a",
                "range guard",
            )
            with pytest.raises(AdmissionError, match="no longer retained"):
                await replay_range(
                    js,
                    consumer=shadow,
                    registry=ReplayRegistry("consumer"),
                    connect=connect_runtime(database),
                    run=spec,
                )
            assert effects(database) == []

    asyncio.run(run())


def test_live_side_effect_consumer_never_accepts_replay(database: Database) -> None:
    async def run() -> None:
        async with broker() as (js, binding):
            await js.publish(binding.subject, b'{"event_id":"x","world_id":"W1"}')
            live = make_consumer(
                database.runtime_dsn, "test/live"
            )  # allow_replay False
            spec = ReplayRun(
                "replay-live",
                "test/live",
                "shadow-test",
                binding.stream,
                binding.subject,
                1,
                1,
                "W1",
                "PRIMARY",
                "operator-a",
                "must refuse",
            )
            with pytest.raises(AdmissionError):
                await replay_range(
                    js,
                    consumer=live,
                    registry=ReplayRegistry("consumer"),
                    connect=connect_runtime(database),
                    run=spec,
                )
            assert effects(database) == []

    asyncio.run(run())
