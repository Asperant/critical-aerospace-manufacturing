"""WP-ML-005 real JetStream publication and event-ID deduplication."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import nats
import pytest
from ai_intelligence.prediction import (
    PREDICTION_SUBJECT,
)
from ai_intelligence.predictive.runtime_composition import compose_prediction_runtime
from ai_intelligence.predictive.serving import PredictionType
from cap_contracts import (
    CorrelationID,
    EntityReference,
    EntityRevision,
    EventEnvelope,
    EventID,
    TraceID,
)
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import ConsumerConfig, DeliverPolicy, StreamConfig
from nats.js.errors import NotFoundError

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[2]
CONTRACT_DIR = ROOT / "services/ai-intelligence/contracts/v1"


class FixtureAdapter:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload

    def predict(self, inputs: object) -> dict[str, Any]:
        del inputs
        return self.payload


def _prediction() -> dict[str, Any]:
    return json.loads((CONTRACT_DIR / "prediction.m1.json").read_text(encoding="utf-8"))


def _envelope(payload: dict[str, Any], event_id: str) -> EventEnvelope:
    target = payload["target_entity"]
    return EventEnvelope(
        event_id=EventID(event_id),
        event_type="PredictionGenerated",
        schema_version=1,
        producer="ai-intelligence",
        world_id=payload["input_context"]["world_id"],
        correlation_id=CorrelationID("correlation-wp-ml-005"),
        causation_id=None,
        trace_id=TraceID("trace-wp-ml-005"),
        occurred_at=datetime(2026, 12, 8, 8, 0, tzinfo=UTC),
        observed_at=datetime(2026, 12, 8, 8, 0, tzinfo=UTC),
        entity_refs=(
            EntityReference(
                target["entity_type"],
                target["entity_id"],
                EntityRevision(target["entity_revision"]),
            ),
        ),
    )


async def _exercise_publication(nats_url: str) -> None:
    connection = await nats.connect(nats_url, connect_timeout=10)  # pyright: ignore[reportUnknownMemberType]
    durable_name = f"wp_ml005_{uuid.uuid4().hex[:12]}"
    stream_name: str | None = None
    stream_created = False
    try:
        jetstream = connection.jetstream()  # pyright: ignore[reportUnknownMemberType]
        try:
            stream_name = await jetstream.find_stream_name_by_subject(
                PREDICTION_SUBJECT
            )
        except NotFoundError:
            stream_name = f"WPML005_{uuid.uuid4().hex[:12].upper()}"
            await jetstream.add_stream(  # pyright: ignore[reportUnknownMemberType]
                config=StreamConfig(
                    name=stream_name,
                    subjects=[PREDICTION_SUBJECT],
                    duplicate_window=30,
                )
            )
            stream_created = True
        initial_info = await jetstream.stream_info(stream_name)
        initial_messages = initial_info.state.messages
        subscription = await jetstream.pull_subscribe(
            PREDICTION_SUBJECT,
            durable=durable_name,
            stream=stream_name,
            config=ConsumerConfig(deliver_policy=DeliverPolicy.NEW),
        )
        payload = _prediction()
        event_id = f"prediction-{uuid.uuid4()}"
        envelope = _envelope(payload, event_id)
        runtime = compose_prediction_runtime(
            ROOT,
            adapters={PredictionType.M1: FixtureAdapter(payload)},
            jetstream=jetstream,
        )

        await runtime.predict_and_publish(PredictionType.M1, object(), envelope)
        await runtime.predict_and_publish(PredictionType.M1, object(), envelope)

        info = await jetstream.stream_info(stream_name)
        assert info.state.messages == initial_messages + 1
        messages = await subscription.fetch(1, timeout=5)
        assert len(messages) == 1
        message = messages[0]
        wire = json.loads(message.data)
        assert wire["envelope"]["event_type"] == "PredictionGenerated"
        assert wire["envelope"]["event_id"] == event_id
        assert wire["payload"] == payload
        await message.ack()

        with pytest.raises(NatsTimeoutError):
            await subscription.fetch(1, timeout=0.2)
    finally:
        if stream_created and stream_name is not None:
            await connection.jetstream().delete_stream(stream_name)  # pyright: ignore[reportUnknownMemberType]
        await connection.close()


def test_prediction_generated_persists_once_in_real_jetstream() -> None:
    nats_url = os.environ.get("CI_NATS_URL")
    if not nats_url:
        pytest.fail("CI_NATS_URL is required for real PredictionGenerated acceptance")
    asyncio.run(_exercise_publication(nats_url))
