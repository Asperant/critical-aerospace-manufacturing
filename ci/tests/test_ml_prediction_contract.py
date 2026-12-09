"""TEST-ML-CONTRACT / TEST-EVT-SCHEMA for WP-ML-005 PredictionGenerated."""

from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from ai_intelligence.prediction import (
    PREDICTION_CONTRACT_ID,
    PREDICTION_EVENT_TYPE,
    PREDICTION_PRODUCER,
    PREDICTION_SUBJECT,
    JetStreamEventPublisher,
    PredictionEventPublisher,
    PredictionPublicationError,
    validate_prediction_semantics,
)
from cap_contracts import (
    BoundaryValidator,
    ContractViolation,
    CorrelationID,
    EntityReference,
    EntityRevision,
    EventEnvelope,
    EventID,
    ProducerAuthorities,
    Registry,
    TraceID,
)

ROOT = Path(__file__).parents[2]
CONTRACT_DIR = ROOT / "services/ai-intelligence/contracts/v1"
REGISTRY = Registry.load(ROOT / "packages/contracts/registry")
AUTHORITIES = ProducerAuthorities.load(
    ROOT / "packages/contracts/producer-authorities.json"
)
DECLARATION = REGISTRY.get(PREDICTION_CONTRACT_ID)
FIXTURES = ("prediction.m1.json", "prediction.m2.json", "prediction.m3.json")


def fixture(name: str) -> dict[str, Any]:
    return json.loads((CONTRACT_DIR / name).read_text(encoding="utf-8"))


def validator() -> BoundaryValidator:
    return BoundaryValidator(DECLARATION, ROOT)


def envelope(
    payload: Mapping[str, Any],
    *,
    event_type: str = PREDICTION_EVENT_TYPE,
    world_id: str | None = None,
    target_revision: str | None = None,
) -> EventEnvelope:
    target = payload["target_entity"]
    context = payload["input_context"]
    return EventEnvelope(
        event_id=EventID("event-prediction-001"),
        event_type=event_type,
        schema_version=1,
        producer=PREDICTION_PRODUCER,
        world_id=world_id or context["world_id"],
        correlation_id=CorrelationID("correlation-001"),
        causation_id=None,
        trace_id=TraceID("trace-001"),
        occurred_at=datetime(2026, 12, 8, 8, 0, tzinfo=UTC),
        observed_at=datetime(2026, 12, 8, 8, 0, tzinfo=UTC),
        entity_refs=(
            EntityReference(
                target["entity_type"],
                target["entity_id"],
                EntityRevision(target_revision or target["entity_revision"]),
            ),
        ),
    )


class CapturePublisher:
    def __init__(self) -> None:
        self.calls: list[tuple[str, bytes, str]] = []

    async def publish(self, subject: str, data: bytes, *, message_id: str) -> None:
        self.calls.append((subject, data, message_id))


class CaptureJetStream:
    def __init__(self) -> None:
        self.calls: list[tuple[str, bytes, Mapping[str, str]]] = []

    async def publish(
        self, subject: str, payload: bytes, *, headers: Mapping[str, str]
    ) -> None:
        self.calls.append((subject, payload, headers))


def test_contract_is_registered_to_ai_prediction_producer() -> None:
    REGISTRY.verify_authorities(AUTHORITIES, repo_root=ROOT)
    REGISTRY.verify(ROOT)
    assert DECLARATION.contract_type == "EVENT"
    assert DECLARATION.sync_semantics == "ASYNC"
    assert DECLARATION.canonical_producer == PREDICTION_PRODUCER
    assert DECLARATION.output_schema.path.endswith("prediction.v1.schema.json")
    assert tuple(ref.path.rsplit("/", 1)[1] for ref in DECLARATION.fixtures) == FIXTURES


@pytest.mark.parametrize("name", FIXTURES)
def test_all_three_model_shapes_validate_at_producer_and_consumer_boundaries(
    name: str,
) -> None:
    payload = fixture(name)
    boundary = validator()
    boundary.validate(payload, role="producer")
    boundary.validate(payload, role="consumer")
    validate_prediction_semantics(payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("model_package_sha256", "not-a-digest"),
        ("feature_set_version", ""),
        ("prediction_schema_version", "ai.prediction.v2"),
    ],
)
def test_invalid_model_identity_is_rejected(field: str, value: object) -> None:
    payload = fixture("prediction.m1.json")
    payload["model_identity"][field] = value
    with pytest.raises(ContractViolation):
        validator().validate(payload, role="producer")


def test_revision_world_and_unknown_output_are_required_and_explicit() -> None:
    payload = fixture("prediction.m1.json")
    del payload["input_context"]["input_revision"]
    with pytest.raises(ContractViolation):
        validator().validate(payload, role="producer")

    payload = fixture("prediction.m1.json")
    payload["result_status"] = "UNKNOWN"
    payload["value"] = {"kind": "UNKNOWN"}
    payload["uncertainty"] = {"kind": "NOT_AVAILABLE", "reason": "INSUFFICIENT_INPUT"}
    validator().validate(payload, role="producer")

    payload["value"] = {"kind": "PROBABILITY", "value": 0.0}
    with pytest.raises(ContractViolation):
        validator().validate(payload, role="producer")


def test_uncertainty_semantics_reject_reversed_interval_and_expiry() -> None:
    payload = fixture("prediction.m2.json")
    payload["uncertainty"]["lower"] = 5000
    with pytest.raises(PredictionPublicationError, match="lower exceeds upper"):
        validate_prediction_semantics(payload)

    payload = fixture("prediction.m2.json")
    payload["valid_until"] = payload["generated_at"]
    with pytest.raises(PredictionPublicationError, match="after generated_at"):
        validate_prediction_semantics(payload)

    payload = fixture("prediction.m3.json")
    payload["prediction_time"]["value"] = "2026-99-99T25:61:00Z"
    with pytest.raises(PredictionPublicationError, match="invalid UTC instant"):
        validate_prediction_semantics(payload)

    payload = fixture("prediction.m1.json")
    payload["uncertainty"]["probability"] = 0.24
    with pytest.raises(PredictionPublicationError, match="does not match value"):
        validate_prediction_semantics(payload)


def test_prediction_publisher_validates_and_emits_one_bound_event() -> None:
    payload = fixture("prediction.m1.json")
    capture = CapturePublisher()
    publication = PredictionEventPublisher(capture, validator())
    asyncio.run(publication.publish(envelope(payload), payload))

    assert len(capture.calls) == 1
    subject, data, message_id = capture.calls[0]
    assert subject == PREDICTION_SUBJECT
    assert message_id == "event-prediction-001"
    wire = json.loads(data)
    assert wire["envelope"]["event_type"] == "PredictionGenerated"
    assert wire["payload"] == payload


def test_jetstream_adapter_uses_event_id_for_redelivery_deduplication() -> None:
    jetstream = CaptureJetStream()
    asyncio.run(
        JetStreamEventPublisher(jetstream).publish(
            PREDICTION_SUBJECT, b"{}", message_id="event-prediction-001"
        )
    )
    assert jetstream.calls == [
        (
            PREDICTION_SUBJECT,
            b"{}",
            {"Nats-Msg-Id": "event-prediction-001"},
        )
    ]


@pytest.mark.parametrize(
    ("world_id", "target_revision"),
    [("other-world", None), (None, "other-revision")],
)
def test_prediction_publisher_rejects_mismatched_world_or_target(
    world_id: str | None, target_revision: str | None
) -> None:
    payload = fixture("prediction.m1.json")
    capture = CapturePublisher()
    publication = PredictionEventPublisher(capture, validator())
    with pytest.raises(PredictionPublicationError):
        asyncio.run(
            publication.publish(
                envelope(payload, world_id=world_id, target_revision=target_revision),
                payload,
            )
        )
    assert capture.calls == []


def test_prediction_publisher_rejects_noncanonical_event_and_bad_payload() -> None:
    payload = fixture("prediction.m1.json")
    capture = CapturePublisher()
    publication = PredictionEventPublisher(capture, validator())

    with pytest.raises(PredictionPublicationError, match="event binding"):
        asyncio.run(
            publication.publish(
                envelope(payload, event_type="PredictionCreated"), payload
            )
        )

    invalid = copy.deepcopy(payload)
    invalid["input_context"]["input_revision"] = ""
    with pytest.raises(ContractViolation):
        asyncio.run(publication.publish(envelope(payload), invalid))
    assert capture.calls == []


def test_publisher_requires_prediction_contract_validator() -> None:
    other = BoundaryValidator(REGISTRY.get("ai.tool-interface.v1"), ROOT)
    with pytest.raises(ValueError, match="ai.prediction.v1"):
        PredictionEventPublisher(CapturePublisher(), other)
