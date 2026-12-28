"""Twin consumer worker process for the AV-SCEN-06 crash drill (WP-TEST-004).

Runs the real Twin JetStream consumer against a disposable broker/database. With
``--crash-after-commit`` the first delivery's ACK is never sent: once the
projection transaction has committed, the worker writes ``--marker`` and blocks,
so the driver can SIGKILL the process inside the commit-before-ACK window.
"""

# pyright: reportMissingImports=false, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import Any, cast

import nats
import psycopg
from cap_event_consumer import jetstream as jetstream_module
from cap_event_consumer.consumer import DeliveryContext
from cap_event_consumer.jetstream import Binding, JetStreamConsumer, JetStreamDelivery
from cap_event_consumer.ledger import ProcessedMessageLedger
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import DeliverPolicy
from operational_twin.nats_consumer import build_consumer
from operational_twin.postgres_projection import PostgresProjectionStore
from operational_twin.projector import ProjectionState, Projector
from psycopg.rows import DictRow, dict_row

WORLD = "OUTBOX-TEST-WORLD"


def connect(dsn: str) -> psycopg.Connection[DictRow]:
    return cast(
        psycopg.Connection[DictRow],
        psycopg.connect(dsn, row_factory=cast(Any, dict_row)),
    )


async def run(args: argparse.Namespace) -> None:
    marker = Path(args.marker)
    if args.crash_after_commit:

        class CrashBeforeAck(JetStreamDelivery):
            async def ack(self) -> None:
                marker.write_text("committed-not-acked\n", encoding="utf-8")
                await asyncio.Event().wait()  # killed here; the ACK is never sent

        jetstream_module.JetStreamDelivery = CrashBeforeAck  # type: ignore[misc]
    nc = await nats.connect(args.nats, connect_timeout=5)
    js = nc.jetstream()
    store = PostgresProjectionStore(args.scope)
    consumer = build_consumer(
        ledger=ProcessedMessageLedger("twin_consumer"),
        scope=args.scope,
        connect=lambda: connect(args.twin_dsn),
        projector=Projector(ProjectionState(WORLD)),
        projection_store=store,
        expected_world_id=WORLD,
        freshness_is_degraded=lambda: False,
    )
    subscription = await JetStreamConsumer.bind(
        js,
        Binding(
            stream=args.stream,
            subject=args.subject,
            durable=args.durable,
            ack_wait=args.ack_wait,
            max_deliver=10,
            deliver_policy=DeliverPolicy.ALL,
        ),
        consumer,
        DeliveryContext(),
        ack_timeout=5,
    )
    marker.with_suffix(".ready").write_text("ready\n", encoding="utf-8")
    while True:
        try:
            await subscription.receive_once(timeout=5)
        except NatsTimeoutError:
            continue


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nats", required=True)
    parser.add_argument("--stream", required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--durable", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--twin-dsn", required=True)
    parser.add_argument("--marker", required=True)
    parser.add_argument("--ack-wait", type=int, default=2)
    parser.add_argument("--crash-after-commit", action="store_true")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
