"""Operator view and controlled re-drive of the Twin consumer's quarantine (WP-EVT-004).

    twin-dead-letters health
    twin-dead-letters list
    twin-dead-letters redrive <dead_letter_id> --initiator <operator>

Re-drive pushes the original quarantined bytes through the same Twin admission,
projection and processed-message ledger; the original event_id is preserved and
an already-applied event resolves as a duplicate. Run it only after the cause is
fixed. Output is JSON; payload bytes are never printed.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from typing import Any

import psycopg
from cap_event_consumer.dead_letter import DeadLetterQueue
from cap_event_consumer.ledger import ProcessedMessageLedger
from operational_twin.nats_consumer import build_consumer
from operational_twin.postgres_projection import PostgresProjectionStore
from operational_twin.projector import ProjectionState, Projector
from psycopg.rows import DictRow, dict_row

from .config import Settings

SCHEMA = "twin_consumer"


def _json(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="twin-dead-letters", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("health")
    commands.add_parser("list")
    redrive = commands.add_parser("redrive")
    redrive.add_argument("dead_letter_id", type=int)
    redrive.add_argument("--initiator", required=True)
    args = parser.parse_args(argv)

    settings = Settings.from_env()

    def connect() -> psycopg.Connection[DictRow]:
        return psycopg.Connection[DictRow].connect(
            settings.pg_dsn, row_factory=dict_row, connect_timeout=10
        )

    queue = DeadLetterQueue(SCHEMA)
    if args.command in ("health", "list"):
        with connect() as connection:
            result: Any = (
                queue.health(connection, settings.consumer_scope)
                if args.command == "health"
                else queue.open_entries(connection, settings.consumer_scope)
            )
        print(json.dumps(result, default=_json, indent=2))
        return 0

    consumer = build_consumer(
        ledger=ProcessedMessageLedger(SCHEMA),
        scope=settings.consumer_scope,
        connect=connect,
        projector=Projector(ProjectionState(settings.world_id, settings.branch_id)),
        projection_store=PostgresProjectionStore(settings.consumer_scope),
        expected_world_id=settings.world_id,
        expected_branch_id=settings.branch_id,
    )
    consumer.dead_letters = queue
    try:
        outcome = consumer.redrive(args.dead_letter_id, initiator=args.initiator)
    except Exception as error:  # noqa: BLE001 - reported, entry stays quarantined
        print(
            json.dumps(
                {
                    "dead_letter_id": args.dead_letter_id,
                    "status": "QUARANTINED",
                    "error": f"{type(error).__name__}: {error}"[:500],
                }
            )
        )
        return 1
    print(
        json.dumps(
            {
                "dead_letter_id": args.dead_letter_id,
                "status": "REDRIVEN",
                "outcome": outcome.value,
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
