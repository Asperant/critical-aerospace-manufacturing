"""Vision serving worker over REAL SeaweedFS, PostgreSQL and JetStream together
(WP-VIS-001 TEST-VIS-PIPELINE, TEST-VIS-001-004; FR-VIS-001, FR-VIS-009).

An inspection image is written to the real artifact store with the writer identity.
An `InspectionRequested` envelope referencing it is published to a real JetStream
stream. The production `VisionWorker` reads the bytes with the reader identity
through `ArtifactStore`, commits the observation to its PostgreSQL outbox, and
publishes it. The test reads the observation back from JetStream and validates it
against the registered contract as a consumer would. A reference whose checksum
does not match the stored bytes is refused by the real read: no outbox row, no
published observation. Missing infrastructure fails, it never skips.

The image is a SYNTHETIC test input, not model-performance evidence.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import uuid
from datetime import UTC, datetime
from typing import Any

import nats
import psycopg
import pytest
from cap_artifacts import ArtifactStore, IntegrityError, S3Client, StoreConfig
from cap_contracts import BoundaryValidator
from cap_event_consumer.consumer import DeliveryContext
from cap_event_consumer.jetstream import Binding, JetStreamConsumer
from cap_event_consumer.ledger import Outcome
from conftest import encode_png, gray, request_for, textured
from nats.js.api import DeliverPolicy
from nats.js.errors import NotFoundError
from psycopg.rows import DictRow, dict_row
from test_worker_idempotency import Publisher, _runtime_database, request_envelope
from vision_service.worker import VisionWorker, WorkerConfig

pytestmark = pytest.mark.integration

WORLD = "world-production"
CONTEXT = {"world_id": WORLD, "simulation_run_id": None, "branch_id": None}


def _client(role: str) -> S3Client:
    return S3Client(StoreConfig.from_env(role=role))


def _stored_image(writer: ArtifactStore, suffix: str) -> dict[str, Any]:
    image = textured(seed=17)
    image[22:26, 8:15] = 1.0
    ref = writer.store(
        encode_png(gray(image)),
        artifact_type="inspection_image",
        artifact_class="OPERATIONAL_EVIDENCE",
        retention_class="RC-B",
        content_type="image/png",
        format_version="png/1",
        logical_owner="vision-service",
        producer={"service": "vision-integration-test", "version": "0.1.0"},
        classification="INTERNAL",
        context=CONTEXT,
        provenance={
            "source_artifacts": [],
            "source_refs": [f"inspection_request:IR-IT-{suffix}"],
        },
    )
    return ref.to_dict()


def test_worker_serves_a_real_stored_artifact_over_real_jetstream(
    observation_validator: BoundaryValidator,
) -> None:
    admin_dsn = os.environ.get("CI_PG_DSN")
    nats_url = os.environ.get("CI_NATS_URL")
    if (
        not admin_dsn
        or not nats_url
        or not os.environ.get("CAP_S3_ENDPOINT")
        or os.environ.get("VISION_TEST_DISPOSABLE") != "1"
    ):
        pytest.fail(
            "disposable PostgreSQL/NATS, CAP_S3_ENDPOINT (infra/compose/stack.sh env) "
            "and explicit VISION_TEST_DISPOSABLE=1 required"
        )

    admin = _client("admin")
    ArtifactStore(admin).ensure_buckets()
    admin.close()
    writer_client, reader_client = _client("writer"), _client("reader")
    writer, reader = ArtifactStore(writer_client), ArtifactStore(reader_client)

    database = _runtime_database(admin_dsn)
    runtime_dsn, _reader_dsn = next(database)
    suffix = uuid.uuid4().hex[:10]
    stream = "VISION_E2E_" + suffix
    input_subject = "vision.e2e." + suffix + ".input"
    output_subject = "vision.e2e." + suffix + ".output"
    durable = "vision-e2e-" + suffix

    def connect() -> psycopg.Connection[DictRow]:
        return psycopg.Connection[DictRow].connect(runtime_dsn, row_factory=dict_row)

    async def scenario() -> None:
        connection = await nats.connect(nats_url, connect_timeout=10)
        js = connection.jetstream()
        bound: JetStreamConsumer | None = None
        stream_created = False
        try:
            try:
                await js.stream_info(stream)
            except NotFoundError:
                await js.add_stream(
                    name=stream, subjects=[input_subject, output_subject]
                )
                stream_created = True
            else:
                pytest.fail("unique Vision test stream already exists; refusing reuse")

            config = WorkerConfig(
                nats_url=nats_url,
                database_dsn=runtime_dsn,
                input_stream=stream,
                input_subject=input_subject,
                input_durable=durable,
                output_subject=output_subject,
                world_id=WORLD,
            )
            worker = VisionWorker(
                reader,
                Publisher(js),
                config,
                clock=lambda: datetime.now(UTC),
                connect=connect,
            )
            bound = await JetStreamConsumer.bind(
                js,
                Binding(
                    stream=stream,
                    subject=input_subject,
                    durable=durable,
                    ack_wait=10,
                    max_deliver=5,
                    deliver_policy=DeliverPolicy.ALL,
                ),
                worker.consumer,
                DeliveryContext(),
                ack_timeout=10,
            )
            output = await js.pull_subscribe(
                output_subject, durable="vision-e2e-reader-" + suffix, stream=stream
            )

            # Negative first: a forged checksum is refused by the real read.
            ref = _stored_image(writer, suffix + "-forged")
            forged = copy.deepcopy(ref)
            forged["checksum"]["value"] = "0" * 64
            body = {
                "envelope": request_envelope().to_mapping(),
                "payload": request_for(forged, world_id=WORLD),
            }
            await js.publish(
                input_subject,
                json.dumps(body).encode(),
                headers={"Nats-Msg-Id": "forged"},
            )
            with pytest.raises(IntegrityError):
                await bound.receive_once(timeout=5)
            assert await worker.publish_pending(limit=5) == 0
            await bound.close()  # leave the refused delivery unACKed and stop it
            bound = None
            await js.delete_consumer(stream, durable)

            # Positive: a genuine stored image is served end to end.
            durable_ok = durable + "-ok"
            config_ok = WorkerConfig(
                nats_url=nats_url,
                database_dsn=runtime_dsn,
                input_stream=stream,
                input_subject=input_subject,
                input_durable=durable_ok,
                output_subject=output_subject,
                world_id=WORLD,
            )
            worker = VisionWorker(
                reader,
                Publisher(js),
                config_ok,
                clock=lambda: datetime.now(UTC),
                connect=connect,
            )
            ref = _stored_image(writer, suffix)
            request = request_for(ref, world_id=WORLD)
            body = {"envelope": request_envelope().to_mapping(), "payload": request}
            await js.publish(
                input_subject,
                json.dumps(body).encode(),
                headers={"Nats-Msg-Id": "real"},
            )
            bound = await JetStreamConsumer.bind(
                js,
                Binding(
                    stream=stream,
                    subject=input_subject,
                    durable=durable_ok,
                    ack_wait=10,
                    max_deliver=5,
                    deliver_policy=DeliverPolicy.LAST,
                ),
                worker.consumer,
                DeliveryContext(),
                ack_timeout=10,
            )
            assert await bound.receive_once(timeout=5) is Outcome.PROCESSED
            assert await worker.publish_pending(limit=5) == 1

            messages = await output.fetch(batch=1, timeout=5)
            published = json.loads(messages[0].data)
            await messages[0].ack()
            observation = published["payload"]
            observation_validator.validate(observation, role="consumer")
            assert published["envelope"]["event_id"] == observation["observation_id"]
            assert published["envelope"]["world_id"] == WORLD
            assert (
                observation["inspection_request_id"] == request["inspection_request_id"]
            )
            assert observation["source_artifact"]["artifact_id"] == ref["artifact_id"]
            assert observation["source_artifact"]["checksum"] == ref["checksum"]
            assert observation["outcome"] == "DEFECT_CANDIDATES"
            box = observation["defects"][0]["localization"]
            assert (box["x"], box["y"]) == (8 / 64, 22 / 64)

            with connect() as db, db.transaction():
                rows = db.execute(
                    "SELECT source_event_id, published_at "
                    "FROM vision.inspection_observation_outbox"
                ).fetchall()
            assert len(rows) == 1 and rows[0]["published_at"] is not None
        finally:
            if bound is not None:
                await bound.close()
            if stream_created:
                await js.delete_stream(stream)
            await connection.close()

    try:
        asyncio.run(scenario())
    finally:
        database.close()
        writer_client.close()
        reader_client.close()
