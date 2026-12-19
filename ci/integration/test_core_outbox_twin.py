"""Real Core outbox → JetStream → durable Twin projection boundary."""

# pyright: reportMissingImports=false, reportUnknownArgumentType=false, reportUnknownMemberType=false, reportUnknownParameterType=false, reportUnknownVariableType=false, reportOptionalMemberAccess=false
# Integration imports are supplied by this job's explicit PYTHONPATH; nats-py
# also exposes incomplete dynamic type information at its transport boundary.

from __future__ import annotations

import asyncio
import json
import os
import secrets
import uuid
from collections.abc import Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import nats
import psycopg
import pytest
from cap_contracts.envelope import EventEnvelope
from cap_demo_runtime.migrate import (
    _simulator_sql,
    _twin_sql,
    migrate_simulator_state,
    migrate_twin_state,
)
from cap_event_consumer.consumer import DeliveryContext, Event
from cap_event_consumer.jetstream import Binding, JetStreamConsumer
from cap_event_consumer.ledger import Outcome, ProcessedMessageLedger
from jsonschema import Draft202012Validator
from manufacturing_core.commands import (
    DispatchLot,
    OutcomeStatus,
    PlaceLotOnHold,
    ReleaseMaterialHold,
)
from manufacturing_core.database import connect_runtime
from manufacturing_core.events_hold_release_v1 import MaterialHoldReleasedEventV1
from manufacturing_core.events_v1 import LotDispatchAuthorizedPayloadV1
from manufacturing_core.events_v2 import LotHeldEventV2
from manufacturing_core.migrate import migrate
from manufacturing_core.outbox import OutboxRecord, OutboxRelay, OutboxRepository
from manufacturing_core.outbox_publisher import JetStreamOutboxPublisher
from manufacturing_core.transitions import CoreTransitionService
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import DeliverPolicy
from nats.js.errors import NotFoundError
from operational_twin.freshness import ProjectionFreshnessMonitor
from operational_twin.nats_consumer import build_consumer
from operational_twin.postgres_projection import PostgresProjectionStore
from operational_twin.projector import AdmissionError, ProjectionState, Projector
from psycopg.conninfo import make_conninfo
from psycopg.rows import DictRow, dict_row
from psycopg.sql import SQL, Identifier, Literal

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class OutboxTwinDatabase:
    admin_dsn: str
    core_runtime_dsn: str
    simulator_runtime_dsn: str
    twin_runtime_dsn: str


@pytest.fixture(scope="module")
def outbox_twin_dsn() -> Iterator[OutboxTwinDatabase]:
    admin_dsn = os.environ.get("CI_PG_DSN")
    if not admin_dsn or os.environ.get("OUTBOX_TWIN_TEST_DISPOSABLE") != "1":
        pytest.fail("real disposable PostgreSQL DSN and explicit opt-in required")
    suffix = uuid.uuid4().hex[:12]
    name = "outbox_twin_" + suffix
    migration_role = name + "_migration"
    core_runtime_role = name + "_core_runtime"
    simulator_runtime_role = name + "_simulator_runtime"
    twin_runtime_role = name + "_twin_runtime"
    migration_password = secrets.token_urlsafe(32)
    core_runtime_password = secrets.token_urlsafe(32)
    simulator_runtime_password = secrets.token_urlsafe(32)
    twin_runtime_password = secrets.token_urlsafe(32)
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        if admin.info.server_version < 180000:
            pytest.fail("this integration requires PostgreSQL 18")
        for role, password in (
            (migration_role, migration_password),
            (core_runtime_role, core_runtime_password),
            (simulator_runtime_role, simulator_runtime_password),
            (twin_runtime_role, twin_runtime_password),
        ):
            admin.execute(
                SQL(
                    "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                    "NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS"
                ).format(Identifier(role), Literal(password))
            )
        admin.execute(SQL("CREATE DATABASE {}").format(Identifier(name)))
        admin.execute(
            SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                Identifier(name), Identifier(migration_role)
            )
        )
    migration_dsn = make_conninfo(
        admin_dsn, dbname=name, user=migration_role, password=migration_password
    )
    core_runtime_dsn = make_conninfo(
        admin_dsn,
        dbname=name,
        user=core_runtime_role,
        password=core_runtime_password,
    )
    simulator_runtime_dsn = make_conninfo(
        admin_dsn,
        dbname=name,
        user=simulator_runtime_role,
        password=simulator_runtime_password,
    )
    twin_runtime_dsn = make_conninfo(
        admin_dsn,
        dbname=name,
        user=twin_runtime_role,
        password=twin_runtime_password,
    )
    admin_database_dsn = make_conninfo(admin_dsn, dbname=name)
    try:
        assert migrate(migration_dsn, core_runtime_role) is True
        with (
            psycopg.Connection[DictRow].connect(
                migration_dsn, row_factory=dict_row
            ) as connection,
            connection.transaction(),
        ):
            migrate_twin_state(
                connection,
                _twin_sql(),
                migration_role,
                twin_runtime_role,
            )
            migrate_simulator_state(
                connection,
                _simulator_sql(),
                simulator_runtime_role,
                core_runtime_role,
                twin_runtime_role,
            )
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(
                SQL("REVOKE CREATE ON DATABASE {} FROM {}").format(
                    Identifier(name), Identifier(migration_role)
                )
            )
        yield OutboxTwinDatabase(
            admin_dsn=admin_database_dsn,
            core_runtime_dsn=core_runtime_dsn,
            simulator_runtime_dsn=simulator_runtime_dsn,
            twin_runtime_dsn=twin_runtime_dsn,
        )
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(SQL("DROP DATABASE {} WITH (FORCE)").format(Identifier(name)))
            for role in (
                core_runtime_role,
                simulator_runtime_role,
                twin_runtime_role,
                migration_role,
            ):
                admin.execute(SQL("DROP ROLE {}").format(Identifier(role)))


def connect_dict(dsn: str) -> psycopg.Connection[DictRow]:
    return psycopg.Connection[DictRow].connect(dsn, row_factory=dict_row)


def core_hold_outbox_record(dsn: str, suffix: str = "1") -> OutboxRecord:
    occurred = datetime(2026, 11, 23, 12 + int(suffix), tzinfo=UTC)
    route_id = f"ROUTE-OUTBOX-{suffix}"
    order_id = f"ORDER-OUTBOX-{suffix}"
    lot_id = f"LOT-OUTBOX-{suffix}"
    revision = f"CORE-REV-{suffix}"
    hold_id = f"HOLD-OUTBOX-{suffix}"
    with connect_runtime(dsn) as connection, connection.transaction():
        connection.execute(
            "INSERT INTO core.manufacturing_route(id, revision) VALUES (%s, %s)",
            (route_id, f"route-r{suffix}"),
        )
        connection.execute(
            "INSERT INTO core.production_order(id, revision, route_id) VALUES (%s, %s, %s)",
            (order_id, f"order-r{suffix}", route_id),
        )
        connection.execute(
            "INSERT INTO core.lot(id, revision, order_id) VALUES (%s, %s, %s)",
            (lot_id, revision, order_id),
        )
        connection.execute(
            "INSERT INTO core.lot_state(id, revision) VALUES (%s, %s)",
            (lot_id, revision),
        )
        command = PlaceLotOnHold.model_validate(
            {
                "idempotency_key": f"hold-outbox-{suffix}",
                "world_id": "OUTBOX-TEST-WORLD",
                "correlation_id": f"CORR-OUTBOX-{suffix}",
                "causation_id": f"INCIDENT-OUTBOX-{suffix}",
                "target": {"entity_type": "Lot", "entity_id": lot_id},
                "expected": {"expected_revision": revision},
                "hold_reason": "inspection anomaly",
                "material_hold_id": hold_id,
            }
        )
        outcome = CoreTransitionService(connection).place_lot_on_hold(
            {"core.lot.place_hold"}, command, now=occurred
        )
        assert outcome.status is OutcomeStatus.ACCEPTED
        records = OutboxRepository(connection).pending()
        matching = [
            item
            for item in records
            if item.event.causation_id == str(command.command_id)
        ]
        assert len(matching) == 1
        record = matching[0]
        hold = connection.execute(
            "SELECT status, placed_command_id FROM core.material_hold WHERE id = %s",
            (hold_id,),
        ).fetchone()
        assert hold is not None and hold["status"] == "ACTIVE"
        assert str(hold["placed_command_id"]) == str(command.command_id)
        assert record.event.causation_id == str(command.command_id)
        assert record.event.correlation_id == command.correlation_id
        return record


def core_dispatch_outbox_record(dsn: str, suffix: str) -> OutboxRecord:
    occurred = datetime.now(UTC)
    route_id = "ROUTE-CORE008"
    order_id = f"ORDER-DISPATCH-OUTBOX-{suffix}"
    lot_id = f"LOT-DISPATCH-OUTBOX-{suffix}"
    revision = f"CORE-DISPATCH-REV-{suffix}"
    with connect_runtime(dsn) as connection, connection.transaction():
        connection.execute(
            "INSERT INTO core.equipment(id, revision) VALUES (%s, %s)",
            ("M1", "equipment-r1"),
        )
        connection.execute(
            "INSERT INTO core.manufacturing_route(id, revision) VALUES (%s, %s)",
            (route_id, "ROUTE-CORE008-r1"),
        )
        connection.execute(
            "INSERT INTO core.route_visit "
            "(route_id, id, revision, position, operation_class_id, equipment_id) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (route_id, "V1", "VISIT-CORE008-r1", 0, "MILL", "M1"),
        )
        connection.execute(
            "INSERT INTO core.production_order(id, revision, route_id) VALUES (%s, %s, %s)",
            (order_id, f"order-dispatch-r{suffix}", route_id),
        )
        connection.execute(
            "INSERT INTO core.lot(id, revision, order_id) VALUES (%s, %s, %s)",
            (lot_id, revision, order_id),
        )
        connection.execute(
            "INSERT INTO core.lot_state(id, revision) VALUES (%s, %s)",
            (lot_id, revision),
        )
        connection.execute(
            "UPDATE core.lot_state SET execution_state = 'QUEUED' WHERE id = %s",
            (lot_id,),
        )
        command = DispatchLot.model_validate(
            {
                "idempotency_key": f"dispatch-outbox-{suffix}",
                "world_id": "OUTBOX-TEST-WORLD",
                "correlation_id": f"CORR-DISPATCH-OUTBOX-{suffix}",
                "target": {"entity_type": "Lot", "entity_id": lot_id},
                "expected": {"expected_revision": revision},
                "operation_id": f"OP-DISPATCH-{suffix}",
                "resource_id": "M1",
            }
        )
        outcome = CoreTransitionService(connection).dispatch_lot(
            {"core.lot.dispatch"},
            command,
            resource_available=True,
            now=occurred,
            expected_world_id="OUTBOX-TEST-WORLD",
        )
        assert outcome.status is OutcomeStatus.ACCEPTED
        records = OutboxRepository(connection).pending()
        matching = [
            item
            for item in records
            if item.event.causation_id == str(command.command_id)
        ]
        assert len(matching) == 1
        record = matching[0]
        assert record.event.event_type == "production.lot-dispatch-authorized"
        assert record.event.correlation_id == command.correlation_id
        assert record.event.world_id == command.world_id
        return record


def core_release_outbox_record(
    dsn: str, held_record: OutboxRecord, suffix: str = "1"
) -> OutboxRecord:
    event = held_record.event
    assert isinstance(event, LotHeldEventV2)
    payload = event.payload
    lot_id = event.entity_refs[0].id
    revision = payload.lot_revision
    hold_id = payload.material_hold_id
    occurred = datetime(2026, 11, 23, 15, tzinfo=UTC)
    command = ReleaseMaterialHold.model_validate(
        {
            "idempotency_key": f"release-outbox-{suffix}",
            "world_id": event.world_id,
            "correlation_id": f"CORR-RELEASE-OUTBOX-{suffix}",
            "target": {"entity_type": "Lot", "entity_id": lot_id},
            "expected": {"expected_revision": revision},
            "hold_id": hold_id,
            "release_reason": "reinspection accepted",
        }
    )
    with connect_runtime(dsn) as connection, connection.transaction():
        outcome = CoreTransitionService(connection).release_material_hold(
            {"core.material.release_hold"}, command, now=occurred
        )
        assert outcome.status is OutcomeStatus.ACCEPTED
        matches = [
            record
            for record in OutboxRepository(connection).pending()
            if record.event.causation_id == str(command.command_id)
        ]
        assert len(matches) == 1
        record = matches[0]
        released = connection.execute(
            "SELECT status, released_command_id FROM core.material_hold WHERE id = %s",
            (hold_id,),
        ).fetchone()
        assert released is not None and released["status"] == "RELEASED"
        assert str(released["released_command_id"]) == str(command.command_id)
        assert record.event.event_type == "production.material-hold-released"
        assert isinstance(record.event, MaterialHoldReleasedEventV1)
        assert record.event.causation_id == str(command.command_id)
        assert record.event.world_id == event.world_id
        assert record.event.payload.actor_id is None
        return record


async def _publish_and_project(database: OutboxTwinDatabase, nats_url: str) -> None:
    first_record = core_hold_outbox_record(database.core_runtime_dsn, "1")
    nc = await nats.connect(nats_url, connect_timeout=10)
    js = nc.jetstream()
    run_id = uuid.uuid4().hex[:10]
    stream = f"TWIN_EVENTS_{run_id.upper()}"
    subject = f"cap.twin.outbox.{run_id}"
    durable = f"twin-outbox-test-{run_id}"
    scope = f"twin-outbox-test-{run_id}"
    subscription: JetStreamConsumer | None = None
    stream_created = False
    try:
        try:
            await js.stream_info(stream)
        except NotFoundError:
            await js.add_stream(name=stream, subjects=[subject])
            stream_created = True
        else:
            pytest.fail(
                "dedicated Twin test stream already exists; refusing to reuse it"
            )

        publisher = JetStreamOutboxPublisher(js, stream, subject)

        class FailAfterAck:
            ack_seq: int | None = None

            async def publish(self, outbox_record: OutboxRecord) -> object:
                ack = await publisher.publish(outbox_record)
                self.ack_seq = ack.seq
                raise RuntimeError("simulated relay crash after JetStream ACK")

        # A crash after ACK leaves a retryable row; JetStream deduplicates the
        # restart by EventID, then the relay marks it published after the next ACK.
        failed_attempt = FailAfterAck()
        with connect_dict(database.core_runtime_dsn) as connection:
            relay = OutboxRelay(connection)
            assert await relay.publish_pending_async(failed_attempt, limit=25) == 0
            with connection.transaction():
                failed = OutboxRepository(connection).get(first_record.outbox_id)
        assert failed is not None
        assert failed.publication_status == "PENDING"
        assert failed.attempt_count == 1
        assert failed.last_error == "RuntimeError"
        assert failed_attempt.ack_seq is not None

        second_record = core_hold_outbox_record(database.core_runtime_dsn, "2")
        release_record = core_release_outbox_record(
            database.core_runtime_dsn, first_record
        )
        records = (first_record, second_record, release_record)
        with connect_dict(database.core_runtime_dsn) as connection:
            assert (
                await OutboxRelay(connection).publish_pending_async(publisher, limit=25)
                == 3
            )
        with connect_dict(database.admin_dsn) as connection, connection.transaction():
            published = [
                OutboxRepository(connection).get(record.outbox_id) for record in records
            ]
        assert all(item is not None for item in published)
        assert published[0] is not None
        assert published[0].publication_status == "PUBLISHED"
        assert published[0].attempt_count == 1
        assert published[1] is not None
        assert published[1].publication_status == "PUBLISHED"
        info = await js.stream_info(stream)
        assert info.state.last_seq == failed_attempt.ack_seq + 2

        store = PostgresProjectionStore(scope)
        projector = Projector(ProjectionState("OUTBOX-TEST-WORLD"))
        freshness = ProjectionFreshnessMonitor(
            connect=lambda: connect_dict(database.twin_runtime_dsn),
            projection_store=store,
            projector=projector,
        )

        def persisted_freshness() -> str:
            with (
                connect_dict(database.twin_runtime_dsn) as connection,
                connection.transaction(),
            ):
                return store.restore_projector(
                    connection, world_id="OUTBOX-TEST-WORLD"
                ).health()["freshness"]

        with (
            psycopg.connect(database.twin_runtime_dsn, autocommit=True) as twin_runtime,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
        ):
            twin_runtime.execute("SELECT id FROM core.lot LIMIT 1")
        consumer = build_consumer(
            ledger=ProcessedMessageLedger("twin_consumer"),
            scope=scope,
            connect=lambda: connect_dict(database.twin_runtime_dsn),
            projector=projector,
            projection_store=store,
            expected_world_id="OUTBOX-TEST-WORLD",
            freshness_is_degraded=freshness.is_degraded,
        )
        received_envelopes: list[EventEnvelope] = []
        identify = consumer.identify

        def capture_envelope(data: bytes) -> Event:
            event = identify(data)
            envelope = event.body.get("envelope")
            if not isinstance(envelope, Mapping):
                raise AssertionError("published EVT-002 envelope is missing")
            received_envelopes.append(EventEnvelope.from_mapping(envelope))
            return event

        consumer.identify = capture_envelope
        subscription = await JetStreamConsumer.bind(
            js,
            Binding(
                stream=stream,
                subject=subject,
                durable=durable,
                ack_wait=30,
                max_deliver=10,
                deliver_policy=DeliverPolicy.ALL,
            ),
            consumer,
            DeliveryContext(),
            ack_timeout=5,
        )
        info = await js.consumer_info(stream, durable)
        assert info.num_pending == 3
        freshness.observe(
            connected=nc.is_connected,
            pending=info.num_pending,
            ack_pending=info.num_ack_pending,
        )
        assert freshness.is_degraded()

        for pending_after_receive in (2, 1, 0):
            assert await subscription.receive_once(timeout=10) is Outcome.PROCESSED
            info = await js.consumer_info(stream, durable)
            assert info.num_pending == pending_after_receive
            freshness.observe(
                connected=nc.is_connected,
                pending=info.num_pending,
                ack_pending=info.num_ack_pending,
            )
            expected_freshness = "DEGRADED" if pending_after_receive else "FRESH"
            assert persisted_freshness() == expected_freshness

        assert [item.event_id for item in received_envelopes] == [
            record.event.event_id for record in records
        ]
        for received, record in zip(received_envelopes, records, strict=True):
            assert received.correlation_id == record.event.correlation_id
            assert received.causation_id == record.event.causation_id
            assert received.trace_id == record.event.trace_id
            assert received.world_id == record.event.world_id
            assert received.occurred_at == record.event.occurred_at.value
            assert received.observed_at == record.event.observed_at
            assert (
                len(
                    {
                        received.event_id,
                        received.correlation_id,
                        received.causation_id,
                        received.trace_id,
                    }
                )
                == 4
            )

        with pytest.raises(NatsTimeoutError):
            await subscription.receive_once(timeout=0.25)

        # A distinct JetStream message carrying the original release EventID is
        # ACKed as a duplicate without applying the hold removal twice.
        release_wire_record = release_record.event.model_dump(mode="json")
        release_payload = release_wire_record.pop("payload")
        release_envelope = EventEnvelope.from_mapping(release_wire_record)
        duplicate_wire = json.dumps(
            {
                "envelope": release_envelope.to_mapping(),
                "payload": release_payload,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        await js.publish(
            subject,
            duplicate_wire,
            headers={"Nats-Msg-Id": f"duplicate-{release_record.event.event_id}"},
        )
        assert await subscription.receive_once(timeout=10) is Outcome.DUPLICATE

        # Exercise admission with a real broker delivery whose envelope is
        # internally valid but scoped to another world. It must NAK and leave
        # both the processed-message ledger and projection unchanged.
        wrong_world_record = records[-1].event.model_dump(mode="json")
        wrong_world_payload = wrong_world_record.pop("payload")
        wrong_world_event_id = f"mis-scoped-{uuid.uuid4().hex}"
        wrong_world_record["event_id"] = wrong_world_event_id
        wrong_world_record["world_id"] = "OTHER-OUTBOX-TEST-WORLD"
        wrong_world_envelope = EventEnvelope.from_mapping(wrong_world_record)
        wrong_world_wire = json.dumps(
            {
                "envelope": wrong_world_envelope.to_mapping(),
                "payload": wrong_world_payload,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        await js.publish(
            subject,
            wrong_world_wire,
            headers={"Nats-Msg-Id": wrong_world_event_id},
        )
        with pytest.raises(AdmissionError, match="world_id: scope mismatch"):
            await subscription.receive_once(timeout=10)

        with connect_dict(database.admin_dsn) as connection:
            applied = connection.execute(
                "SELECT event_id, world_id, aggregate_version FROM twin.applied_event "
                "WHERE consumer_scope=%s ORDER BY applied_at, event_id",
                (scope,),
            ).fetchall()
            rejected_delivery = connection.execute(
                "SELECT count(*) AS rejected_count FROM twin_consumer.processed_message "
                "WHERE consumer_scope=%s AND event_id=%s",
                (scope, wrong_world_event_id),
            ).fetchone()
            entities = connection.execute(
                "SELECT aggregate_id, state->>'hold_id' AS hold_id, "
                "state->>'hold_reason' AS hold_reason, "
                "state->>'lifecycle' AS lifecycle, "
                "state->>'execution_state' AS execution_state, source_event_id "
                "FROM twin.projection_entity WHERE world_id=%s ORDER BY aggregate_id",
                ("OUTBOX-TEST-WORLD",),
            ).fetchall()
            revision = connection.execute(
                "SELECT source_event_id, status FROM twin.projection_revision "
                "WHERE world_id=%s AND branch_id='PRIMARY'",
                ("OUTBOX-TEST-WORLD",),
            ).fetchone()
            outbox_rows = [
                OutboxRepository(connection).get(record.outbox_id) for record in records
            ]
        assert (
            rejected_delivery is not None and rejected_delivery["rejected_count"] == 0
        )
        assert len(applied) == 3
        assert {row["event_id"] for row in applied} == {
            record.event.event_id for record in records
        }
        assert {row["aggregate_version"] for row in applied} == {1, 2}
        assert len(entities) == 2
        projected_holds = {row["aggregate_id"]: row["hold_id"] for row in entities}
        assert projected_holds == {
            "LOT-OUTBOX-1": None,
            "LOT-OUTBOX-2": "HOLD-OUTBOX-2",
        }
        reasons = {row["aggregate_id"]: row["hold_reason"] for row in entities}
        assert reasons == {"LOT-OUTBOX-1": None, "LOT-OUTBOX-2": "inspection anomaly"}
        assert all(row["lifecycle"] is None for row in entities)
        assert all(row["execution_state"] is None for row in entities)
        source_by_lot = {
            row["aggregate_id"]: row["source_event_id"] for row in entities
        }
        assert source_by_lot == {
            "LOT-OUTBOX-1": release_record.event.event_id,
            "LOT-OUTBOX-2": second_record.event.event_id,
        }
        assert revision is not None and revision["status"] == "FRESH"
        assert revision["source_event_id"] == records[-1].event.event_id
        assert all(item is not None for item in outbox_rows)
        assert all(item.publication_status == "PUBLISHED" for item in outbox_rows)
    finally:
        if subscription is not None:
            await subscription.close()
        with suppress(NotFoundError):
            await js.delete_consumer(stream, durable)
        if stream_created:
            await js.delete_stream(stream)
        await nc.drain()


def test_real_core_outbox_to_durable_twin_projection(
    outbox_twin_dsn: OutboxTwinDatabase,
) -> None:
    nats_url = os.environ.get("CI_NATS_URL")
    if not nats_url:
        pytest.fail("CI_NATS_URL is required for real JetStream acceptance")
    asyncio.run(_publish_and_project(outbox_twin_dsn, nats_url))


async def _publish_dispatch_and_project_to_twin(
    database: OutboxTwinDatabase, nats_url: str
) -> None:
    run_id = uuid.uuid4().hex[:10]
    record = core_dispatch_outbox_record(database.core_runtime_dsn, run_id)
    nc = await nats.connect(nats_url, connect_timeout=10)
    js = nc.jetstream()
    stream = f"CORE_DISPATCH_{run_id.upper()}"
    # This is a per-run test subject. The contract declares no deployed broker subject.
    subject = f"cap.test.core.dispatch.{run_id}"
    durable = f"core-dispatch-test-{run_id}"
    stream_created = False
    subscription: JetStreamConsumer | None = None
    try:
        await js.add_stream(name=stream, subjects=[subject])
        stream_created = True
        publisher = JetStreamOutboxPublisher(js, stream, subject)

        class FailAfterAck:
            ack_seq: int | None = None

            async def publish(self, outbox_record: OutboxRecord) -> object:
                ack = await publisher.publish(outbox_record)
                self.ack_seq = ack.seq
                raise RuntimeError("simulated dispatch relay crash after JetStream ACK")

        failed_attempt = FailAfterAck()
        with connect_dict(database.core_runtime_dsn) as connection:
            relay = OutboxRelay(connection)
            assert await relay.publish_pending_async(failed_attempt, limit=1) == 0
            with connection.transaction():
                failed = OutboxRepository(connection).get(record.outbox_id)
        assert failed is not None
        assert failed.publication_status == "PENDING"
        assert failed.attempt_count == 1
        assert failed.last_error == "RuntimeError"
        assert failed_attempt.ack_seq is not None

        with connect_dict(database.core_runtime_dsn) as connection:
            assert (
                await OutboxRelay(connection).publish_pending_async(publisher, limit=1)
                == 1
            )
        with connect_dict(database.admin_dsn) as connection:
            published = OutboxRepository(connection).get(record.outbox_id)
        assert published is not None
        assert published.publication_status == "PUBLISHED"
        assert published.attempt_count == 1

        info = await js.stream_info(stream)
        assert info.state.last_seq == failed_attempt.ack_seq
        scope = f"twin-dispatch-test-{run_id}"
        store = PostgresProjectionStore(scope)
        projector = Projector(ProjectionState("OUTBOX-TEST-WORLD"))
        consumer = build_consumer(
            ledger=ProcessedMessageLedger("twin_consumer"),
            scope=scope,
            connect=lambda: connect_dict(database.twin_runtime_dsn),
            projector=projector,
            projection_store=store,
            expected_world_id="OUTBOX-TEST-WORLD",
        )
        delivered: list[Event] = []
        identify = consumer.identify

        def capture_delivery(data: bytes) -> Event:
            event = identify(data)
            delivered.append(event)
            return event

        consumer.identify = capture_delivery
        subscription = await JetStreamConsumer.bind(
            js,
            Binding(
                stream=stream,
                subject=subject,
                durable=durable,
                ack_wait=30,
                max_deliver=10,
                deliver_policy=DeliverPolicy.ALL,
            ),
            consumer,
            DeliveryContext(),
            ack_timeout=5,
        )
        assert await subscription.receive_once(timeout=10) is Outcome.PROCESSED
        assert len(delivered) == 1
        wire = delivered[0].body
        assert isinstance(wire, dict)
        envelope_value = wire.get("envelope")
        payload_value = wire.get("payload")
        assert isinstance(envelope_value, dict)
        assert isinstance(payload_value, dict)
        envelope = EventEnvelope.from_mapping(envelope_value)
        payload = LotDispatchAuthorizedPayloadV1.model_validate(payload_value)
        schema_path = Path(
            "services/manufacturing-core/contracts/v1/lot-dispatch-authorized.v1.schema.json"
        )
        payload_schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator(payload_schema).validate(payload_value)
        assert envelope.event_id == record.event.event_id
        assert envelope.event_type == "production.lot-dispatch-authorized"
        assert envelope.schema_version == 1
        assert envelope.world_id == "OUTBOX-TEST-WORLD"
        assert envelope.correlation_id == record.event.correlation_id
        assert envelope.causation_id == record.event.causation_id
        assert envelope.trace_id == record.event.trace_id
        assert payload.lot_id == record.event.entity_refs[0].id
        assert payload.lot_revision == record.event.entity_refs[0].revision
        assert payload.dispatch_id == record.event.causation_id
        consumer_info = await js.consumer_info(stream, durable)
        for _ in range(20):
            if consumer_info.num_pending == 0 and consumer_info.num_ack_pending == 0:
                break
            await asyncio.sleep(0.05)
            consumer_info = await js.consumer_info(stream, durable)
        assert consumer_info.num_pending == 0
        assert consumer_info.num_ack_pending == 0

        with connect_dict(database.admin_dsn) as connection:
            applied = connection.execute(
                "SELECT event_id, world_id, aggregate_version "
                "FROM twin.applied_event WHERE consumer_scope=%s",
                (scope,),
            ).fetchall()
            entity = connection.execute(
                "SELECT aggregate_id, state->>'dispatch_id' AS dispatch_id, "
                "state->>'dispatchable' AS dispatchable, source_event_id "
                "FROM twin.projection_entity WHERE world_id=%s AND branch_id='PRIMARY'",
                ("OUTBOX-TEST-WORLD",),
            ).fetchone()
            revision = connection.execute(
                "SELECT source_event_id, status FROM twin.projection_revision "
                "WHERE world_id=%s AND branch_id='PRIMARY'",
                ("OUTBOX-TEST-WORLD",),
            ).fetchone()
            published = OutboxRepository(connection).get(record.outbox_id)
        assert len(applied) == 1
        assert applied[0]["event_id"] == record.event.event_id
        assert applied[0]["world_id"] == "OUTBOX-TEST-WORLD"
        assert applied[0]["aggregate_version"] == payload.aggregate_version
        assert entity is not None
        assert entity["aggregate_id"] == payload.lot_id
        assert entity["dispatch_id"] == payload.dispatch_id
        assert entity["dispatchable"] == "true"
        assert entity["source_event_id"] == record.event.event_id
        assert revision is not None
        assert revision["source_event_id"] == record.event.event_id
        assert revision["status"] == "FRESH"
        assert published is not None and published.publication_status == "PUBLISHED"
    finally:
        if subscription is not None:
            await subscription.close()
        with suppress(NotFoundError):
            await js.delete_consumer(stream, durable)
        if stream_created:
            await js.delete_stream(stream)
        await nc.drain()


def test_real_core_dispatch_outbox_to_durable_twin_projection(
    outbox_twin_dsn: OutboxTwinDatabase,
) -> None:
    nats_url = os.environ.get("CI_NATS_URL")
    if not nats_url:
        pytest.fail("CI_NATS_URL is required for real JetStream acceptance")
    asyncio.run(_publish_dispatch_and_project_to_twin(outbox_twin_dsn, nats_url))
