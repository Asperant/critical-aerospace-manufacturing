"""FR-EVT-009: replay as a first-class ReplayRun, never a hidden offset reset.

A ReplayRun names its source stream range, target consumer scope and isolated
target, World/branch, initiator and purpose. Replay deliveries are admitted only
while that run is RUNNING and only for events of its World/branch; they use a
ledger scope per target so the live ledger is untouched and a repeated replay
into the same target never applies an effect twice. Consumers with live side
effects keep `allow_replay=False` and reject replay outright (EV-INV-07).
"""

import math
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass

from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import AckPolicy, ConsumerConfig, DeliverPolicy
from nats.js.client import JetStreamContext
from psycopg import Connection, sql
from psycopg.pq import TransactionStatus
from psycopg.rows import DictRow

from cap_event_consumer.consumer import AdmissionError, Consumer, DeliveryContext, Event
from cap_event_consumer.dead_letter import summarize
from cap_event_consumer.jetstream import JetStreamDelivery
from cap_event_consumer.ledger import Outcome


@dataclass(frozen=True)
class ReplayRun:
    replay_id: str
    consumer_scope: str
    target: str
    source_stream: str
    source_subject: str
    first_sequence: int
    last_sequence: int
    world_id: str
    branch_id: str
    initiator: str
    purpose: str

    def validate(self) -> None:
        texts = (
            self.replay_id,
            self.consumer_scope,
            self.target,
            self.source_stream,
            self.source_subject,
            self.world_id,
            self.branch_id,
            self.initiator,
            self.purpose,
        )
        if not all(value.strip() for value in texts):
            raise ValueError("every ReplayRun field is required")
        if self.first_sequence < 1 or self.last_sequence < self.first_sequence:
            raise ValueError("replay source range must be 1 <= first <= last")


def event_scope(body: Mapping[str, object]) -> tuple[object, object]:
    """World and branch named by the event envelope (or flat event body)."""
    envelope = body.get("envelope", body)
    if not isinstance(envelope, Mapping):
        return None, None
    return envelope.get("world_id"), envelope.get("branch_id")


@dataclass(frozen=True)
class ReplayRegistry:
    """ReplayRun table in the consumer's private schema (migration 0002)."""

    schema: str

    def _table(self) -> sql.Composed:
        return sql.SQL("{}.{}").format(
            sql.Identifier(self.schema), sql.Identifier("replay_run")
        )

    def start(self, connection: Connection[DictRow], run: ReplayRun) -> None:
        run.validate()
        connection.execute(
            sql.SQL(
                "INSERT INTO {} (replay_id, consumer_scope, target, source_stream, "
                "source_subject, first_sequence, last_sequence, world_id, branch_id, "
                "initiator, purpose) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            ).format(self._table()),
            (
                run.replay_id,
                run.consumer_scope,
                run.target,
                run.source_stream,
                run.source_subject,
                run.first_sequence,
                run.last_sequence,
                run.world_id,
                run.branch_id,
                run.initiator,
                run.purpose,
            ),
        )

    def get(self, connection: Connection[DictRow], replay_id: str) -> DictRow | None:
        return connection.execute(
            sql.SQL("SELECT * FROM {} WHERE replay_id = %s").format(self._table()),
            (replay_id,),
        ).fetchone()

    def admit(
        self,
        connection: Connection[DictRow],
        *,
        consumer_scope: str,
        context: DeliveryContext,
        event: Event,
    ) -> None:
        """Inside the delivery transaction: the run must be live and match."""
        if connection.info.transaction_status != TransactionStatus.INTRANS:
            raise ValueError("an active caller-owned transaction is required")
        row = connection.execute(
            sql.SQL(
                "SELECT consumer_scope, target, world_id, branch_id, status "
                "FROM {} WHERE replay_id = %s FOR SHARE"
            ).format(self._table()),
            (context.replay_id,),
        ).fetchone()
        if row is None or row["status"] != "RUNNING":
            raise AdmissionError("replay requires a RUNNING ReplayRun")
        if row["consumer_scope"] != consumer_scope or row["target"] != context.target:
            raise AdmissionError("ReplayRun does not name this consumer and target")
        world, branch = event_scope(event.body)
        if world != row["world_id"]:
            raise AdmissionError("replayed event belongs to another World")
        if branch is not None and branch != row["branch_id"]:
            raise AdmissionError("replayed event belongs to another branch")

    def finish(
        self,
        connection: Connection[DictRow],
        replay_id: str,
        *,
        processed: int,
        duplicate: int,
        failure: str | None = None,
    ) -> None:
        updated = connection.execute(
            sql.SQL(
                "UPDATE {} SET status = %s, completed_at = transaction_timestamp(), "
                "processed_count = %s, duplicate_count = %s, failure_summary = %s "
                "WHERE replay_id = %s AND status = 'RUNNING'"
            ).format(self._table()),
            (
                "FAILED" if failure else "COMPLETED",
                processed,
                duplicate,
                failure[:500] if failure else None,
                replay_id,
            ),
        ).rowcount
        if updated != 1:
            raise ValueError("ReplayRun is not RUNNING")


async def replay_range(
    js: JetStreamContext,
    *,
    consumer: Consumer,
    registry: ReplayRegistry,
    connect: Callable[[], Connection[DictRow]],
    run: ReplayRun,
    fetch_timeout: float = 2.0,
    ack_timeout: float = 5.0,
) -> DictRow:
    """Register the ReplayRun, re-deliver its exact stream range, close the run.

    Uses an ephemeral consumer starting at `first_sequence`; the live durable,
    its ledger scope and canonical event history are untouched. Any refused or
    failed delivery stops the replay and marks the run FAILED (never skipped).
    """
    run.validate()
    if run.consumer_scope != consumer.scope:
        raise ValueError("ReplayRun names another consumer scope")
    if not math.isfinite(fetch_timeout) or fetch_timeout <= 0:
        raise ValueError("finite positive fetch timeout required")
    with connect() as connection, connection.transaction():
        registry.start(connection, run)
    counts = {Outcome.PROCESSED: 0, Outcome.DUPLICATE: 0}
    failure: str | None = None
    subscription = None
    try:
        state = (await js.stream_info(run.source_stream)).state
        if state.first_seq > run.first_sequence or state.last_seq < run.last_sequence:
            raise AdmissionError(
                "replay source range is no longer retained by the stream "
                f"({state.first_seq}..{state.last_seq})"
            )
        subscription = await js.pull_subscribe(
            run.source_subject,
            stream=run.source_stream,
            config=ConsumerConfig(
                deliver_policy=DeliverPolicy.BY_START_SEQUENCE,
                opt_start_seq=run.first_sequence,
                ack_policy=AckPolicy.EXPLICIT,
                max_deliver=1,
                inactive_threshold=60.0,
            ),
        )
        context = DeliveryContext(
            replay=True, replay_id=run.replay_id, target=run.target
        )
        done = False
        while not done:
            try:
                messages = await subscription.fetch(batch=1, timeout=fetch_timeout)
            except NatsTimeoutError:
                break  # no further subject messages inside the stream
            for message in messages:
                if message.metadata.sequence.stream > run.last_sequence:
                    done = True
                    break
                outcome = await consumer.handle(
                    JetStreamDelivery(message, ack_timeout), context
                )
                counts[outcome] = counts.get(outcome, 0) + 1
                if message.metadata.sequence.stream == run.last_sequence:
                    done = True
                    break
    except Exception as error:
        failure = summarize(error)
        raise
    finally:
        if subscription is not None:
            with suppress(Exception):
                await subscription.unsubscribe()
        with connect() as connection, connection.transaction():
            registry.finish(
                connection,
                run.replay_id,
                processed=counts[Outcome.PROCESSED],
                duplicate=counts[Outcome.DUPLICATE],
                failure=failure,
            )
    with connect() as connection:
        row = registry.get(connection, run.replay_id)
    assert row is not None
    return row
