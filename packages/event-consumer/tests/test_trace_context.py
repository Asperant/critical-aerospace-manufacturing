"""WP-OBS-002: a delivery is processed inside the publisher's W3C trace (no broker)."""

import asyncio
from dataclasses import dataclass, field
from typing import Any

from cap_event_consumer.consumer import DeliveryContext
from cap_event_consumer.jetstream import JetStreamConsumer
from cap_event_consumer.ledger import Outcome
from cap_observability.propagation import current_trace_id

CARRIED = "0af7651916cd43dd8448eb211c80319c"


@dataclass
class FakeMessage:
    headers: dict[str, str] | None
    subject: str = "cap.core.events"
    data: bytes = b"{}"


@dataclass
class FakeSubscription:
    message: FakeMessage

    async def fetch(self, *, batch: int, timeout: float) -> list[FakeMessage]:
        return [self.message]

    async def unsubscribe(self) -> None:
        return None


@dataclass
class RecordingConsumer:
    seen: list[str | None] = field(default_factory=list)

    async def handle(self, delivery: Any, context: DeliveryContext) -> Outcome:
        self.seen.append(current_trace_id())
        return Outcome.PROCESSED


def receive(headers: dict[str, str] | None) -> str | None:
    consumer = RecordingConsumer()
    boundary = JetStreamConsumer(
        FakeSubscription(FakeMessage(headers)),  # type: ignore[arg-type]
        consumer,  # type: ignore[arg-type]
        DeliveryContext(),
        ack_timeout=1,
    )
    assert asyncio.run(boundary.receive_once(timeout=1)) is Outcome.PROCESSED
    (seen,) = consumer.seen
    return seen


def test_handler_runs_inside_the_carried_trace() -> None:
    traceparent = f"00-{CARRIED}-b7ad6b7169203331-01"
    assert receive({"Nats-Msg-Id": "evt-1", "traceparent": traceparent}) == CARRIED


def test_a_message_without_context_is_still_processed() -> None:
    seen = receive({"Nats-Msg-Id": "evt-1"})
    assert seen != CARRIED
    assert receive(None) != CARRIED
