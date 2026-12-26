"""Transport-neutral, local-commit-before-ACK consumer boundary."""

import asyncio
import json
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from psycopg import Connection
from psycopg.pq import TransactionStatus
from psycopg.rows import DictRow

from cap_event_consumer.dead_letter import DeadLetterQueue, FailureType, summarize
from cap_event_consumer.ledger import Outcome, ProcessedMessageLedger

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Event:
    event_id: str
    body: Mapping[str, object]


@dataclass(frozen=True)
class DeliveryContext:
    """Trusted adapter configuration, never derived from untrusted payload flags."""

    replay: bool = False
    replay_id: str | None = None
    target: str | None = None


class Delivery(Protocol):
    """Adapters may also expose `attempt: int` and `final: bool` (last delivery)."""

    @property
    def data(self) -> bytes: ...
    async def ack(self) -> None: ...
    async def nak(self) -> None: ...


class AdmissionError(ValueError):
    """Adapter must resolve invalid context/order; no destructive fallback."""


class ReplayGuard(Protocol):
    """ReplayRun admission inside the delivery transaction (cap_event_consumer.replay)."""

    def admit(
        self,
        connection: Connection[DictRow],
        *,
        consumer_scope: str,
        context: DeliveryContext,
        event: "Event",
    ) -> None: ...


class _IdentityFailure(Exception):
    """The delivery has no admissible identity: it can never succeed as sent."""

    def __init__(self, error: Exception) -> None:
        super().__init__(str(error))
        self.error = error


def identify_json(data: bytes) -> Event:
    """Minimum identity validation only; adapter validates its published contract."""
    body = json.loads(data)
    if not isinstance(body, dict):
        raise AdmissionError("event must be an object")
    identity = body.get("event_id")
    if not isinstance(identity, str) or not identity.strip():
        raise AdmissionError("original event_id required")
    return Event(identity, body)


@dataclass
class Consumer:
    """One connection/transaction per delivery; business admission stays explicit.

    connect must return an IDLE connection exclusively owned by this delivery.
    admit validates schema/world/order and effects use only the supplied local
    transaction. The lower-level ledger API remains caller-transaction-owned.
    No retry loop, retention, domain transitions or broker routing lives here.

    With `dead_letters` (WP-EVT-004) a live delivery whose identity cannot be
    read is quarantined at once (POISON) and one that still fails on its final
    broker delivery is quarantined as RETRY_EXHAUSTED; the quarantine row is
    committed before the ACK, so nothing is dropped silently. Replay deliveries
    are never quarantined: a failure stops and fails their ReplayRun instead.
    `replay_runs` admits replay only for a RUNNING ReplayRun naming this scope,
    target and the event's World/branch; replay uses a per-target ledger scope.
    """

    ledger: ProcessedMessageLedger
    scope: str
    connect: Callable[[], Connection[DictRow]]
    admit: Callable[[Connection[DictRow], Event, DeliveryContext], None]
    effect: Callable[[Connection[DictRow], Event, DeliveryContext], None]
    identify: Callable[[bytes], Event] = identify_json
    allow_replay: bool = False
    dead_letters: DeadLetterQueue | None = None
    replay_runs: ReplayGuard | None = None
    _counts: dict[str, int] = field(default_factory=dict, init=False)

    def ledger_scope(self, context: DeliveryContext) -> str:
        """Live deliveries use the consumer scope; replay is isolated per target."""
        if context.replay:
            return f"{self.scope}#replay@{context.target}"
        return self.scope

    def _transaction(
        self,
        event: Event,
        context: DeliveryContext,
        after: Callable[[Connection[DictRow], Outcome], None] | None = None,
    ) -> Outcome:
        with self.connect() as connection:
            if connection.info.transaction_status != TransactionStatus.IDLE:
                raise ValueError(
                    "delivery connection must be idle and exclusively owned"
                )
            with connection.transaction():
                if context.replay:
                    if self.replay_runs is None:
                        raise AdmissionError("replay requires a ReplayRun registry")
                    self.replay_runs.admit(
                        connection,
                        consumer_scope=self.scope,
                        context=context,
                        event=event,
                    )

                def local_effect(conn: Connection[DictRow]) -> None:
                    self.admit(conn, event, context)
                    self.effect(conn, event, context)

                outcome = self.ledger.process(
                    connection, self.ledger_scope(context), event.event_id, local_effect
                )
                if after is not None:
                    after(connection, outcome)
            # The transaction manager has successfully committed here.
            return outcome

    def _apply(self, event: Event, context: DeliveryContext) -> Outcome:
        return self._transaction(event, context)

    def _quarantine(
        self,
        data: bytes,
        event: Event | None,
        failure_type: FailureType,
        error: BaseException,
        attempt: int,
    ) -> int:
        assert self.dead_letters is not None
        with self.connect() as connection, connection.transaction():
            return self.dead_letters.record(
                connection,
                consumer_scope=self.scope,
                payload=data,
                event_id=event.event_id if event is not None else None,
                failure_type=failure_type,
                summary=summarize(error),
                attempt=attempt,
            )

    def redrive(self, dead_letter_id: int, *, initiator: str) -> Outcome:
        """Controlled re-processing of one quarantined live delivery (FR-EVT-010).

        The original bytes and event_id go through the same admission, effect and
        ledger; the entry is marked REDRIVEN in that same transaction. A delivery
        that still fails stays QUARANTINED. No new domain event is created.
        """
        if self.dead_letters is None:
            raise ValueError("consumer has no dead-letter queue")
        if not initiator.strip():
            raise ValueError("re-drive initiator is required")
        dead_letters = self.dead_letters
        with self.connect() as connection:
            row = dead_letters.get(connection, self.scope, dead_letter_id)
        if row is None or row["status"] != "QUARANTINED":
            raise ValueError("dead letter is not quarantined in this consumer scope")
        event = self.identify(bytes(row["payload"]))
        if row["event_id"] is not None and event.event_id != row["event_id"]:
            raise ValueError("quarantined payload no longer yields its event_id")

        def resolve(connection: Connection[DictRow], outcome: Outcome) -> None:
            dead_letters.resolve(
                connection,
                self.scope,
                dead_letter_id,
                resolved_by=initiator,
                resolution=outcome.value,
            )

        outcome = self._transaction(event, DeliveryContext(), resolve)
        self._counts["redriven"] = self._counts.get("redriven", 0) + 1
        logger.info(
            "consumer dead letter re-driven",
            extra={
                "consumer_scope": self.scope,
                "dead_letter_id": dead_letter_id,
                "event_id": event.event_id,
                "outcome": outcome.value,
                "initiator": initiator,
            },
        )
        return outcome

    async def handle(self, delivery: Delivery, context: DeliveryContext) -> Outcome:
        started = time.monotonic()
        event: Event | None = None
        try:
            if context.replay and (
                not self.allow_replay or not context.replay_id or not context.target
            ):
                raise AdmissionError(
                    "replay requires an admitted isolated target and ReplayRun"
                )
            try:
                event = self.identify(delivery.data)
                if not event.event_id.strip():
                    raise AdmissionError("original event_id required")
            except Exception as error:
                raise _IdentityFailure(error) from error
            worker = asyncio.create_task(asyncio.to_thread(self._apply, event, context))
            try:
                outcome = await asyncio.shield(worker)
            except asyncio.CancelledError:
                # A thread cannot be killed. Settle its transaction but never ACK
                # this cancelled delivery; committed work is safe on redelivery.
                try:
                    await worker
                except Exception:
                    logger.warning(
                        "consumer cancelled transaction failed",
                        extra={"consumer_scope": self.scope},
                    )
                raise
        except asyncio.CancelledError:
            self._counts["cancelled"] = self._counts.get("cancelled", 0) + 1
            raise
        except Exception as raised:
            self._counts["failed"] = self._counts.get("failed", 0) + 1
            error = raised.error if isinstance(raised, _IdentityFailure) else raised
            logger.warning(
                "consumer processing failed", extra={"consumer_scope": self.scope}
            )
            attempt = int(getattr(delivery, "attempt", 1))
            failure_type = (
                FailureType.POISON
                if isinstance(raised, _IdentityFailure)
                else FailureType.RETRY_EXHAUSTED
                if bool(getattr(delivery, "final", False))
                else None
            )
            if (
                self.dead_letters is not None
                and not context.replay
                and failure_type is not None
            ):
                return await self._settle_quarantine(
                    delivery, event, failure_type, error, attempt
                )
            await delivery.nak()
            if isinstance(raised, _IdentityFailure):
                raise error from None
            raise
        # ACK failure/cancellation is deliberately outside processing-failure NAK:
        # commit may already be durable. Redelivery must consult the ledger.
        try:
            await delivery.ack()
        except BaseException:
            self._counts["ack_failed"] = self._counts.get("ack_failed", 0) + 1
            raise
        self._counts[outcome.value] = self._counts.get(outcome.value, 0) + 1
        logger.info(
            "consumer delivery completed",
            extra={
                "consumer_scope": self.scope,
                "event_id": event.event_id,
                "correlation_id": event.body.get("correlation_id"),
                "outcome": outcome.value,
                "duration_seconds": time.monotonic() - started,
            },
        )
        return outcome

    async def _settle_quarantine(
        self,
        delivery: Delivery,
        event: Event | None,
        failure_type: FailureType,
        error: Exception,
        attempt: int,
    ) -> Outcome:
        try:
            dead_letter_id = await asyncio.to_thread(
                self._quarantine, delivery.data, event, failure_type, error, attempt
            )
        except Exception:
            # Without a durable quarantine row the delivery must stay unACKed.
            self._counts["quarantine_failed"] = (
                self._counts.get("quarantine_failed", 0) + 1
            )
            await delivery.nak()
            raise
        # Alert signal (02 `Quarantine -> Alert`): stable, structured, ERROR level.
        logger.error(
            "consumer delivery quarantined",
            extra={
                "alert": "cap.consumer.dead_letter",
                "consumer_scope": self.scope,
                "dead_letter_id": dead_letter_id,
                "event_id": event.event_id if event is not None else None,
                "failure_type": failure_type.value,
                "attempt": attempt,
            },
        )
        try:
            await delivery.ack()
        except BaseException:
            # The quarantine row is durable; a redelivery refreshes the same row.
            self._counts["ack_failed"] = self._counts.get("ack_failed", 0) + 1
            raise
        self._counts[Outcome.QUARANTINED.value] = (
            self._counts.get(Outcome.QUARANTINED.value, 0) + 1
        )
        return Outcome.QUARANTINED

    def health(self) -> dict[str, object]:
        """Local outcomes only; does not assert broker or database readiness."""
        return {"consumer_scope": self.scope, "delivery_counts": dict(self._counts)}
