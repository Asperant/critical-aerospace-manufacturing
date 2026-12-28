"""Operator command for bounded authenticated Twin event-history rebuilds."""

from __future__ import annotations

import argparse
import json
import os

import httpx
import psycopg
from operational_twin.core_event_history_http import CoreEventHistoryHttpSource
from operational_twin.postgres_projection import PostgresProjectionStore
from operational_twin.rebuild import TwinRebuildJob
from psycopg.rows import DictRow, dict_row

from .config import Settings
from .service_auth import twin_core_event_history_credentials


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("full", "partial"), required=True)
    parser.add_argument("--world-id", required=True)
    parser.add_argument("--simulation-run-id", required=True)
    parser.add_argument("--branch-id", required=True)
    parser.add_argument("--page-size", type=int, default=100)
    args = parser.parse_args()

    settings = Settings.from_env()
    credentials = twin_core_event_history_credentials()
    core_client = httpx.Client(base_url=settings.core_url, timeout=20.0)
    source = CoreEventHistoryHttpSource(
        client=core_client,
        credentials=credentials,
        core_audience="manufacturing-core",
        allow_private_internal_http=(
            settings.core_private_internal_http
            and os.environ.get("CAP_ENVIRONMENT_CLASS") == "DEMO"
        ),
    )

    def connect() -> psycopg.Connection[DictRow]:
        return psycopg.Connection[DictRow].connect(
            settings.pg_dsn, row_factory=dict_row, connect_timeout=10
        )

    store = PostgresProjectionStore(settings.consumer_scope)
    try:
        report = TwinRebuildJob(connect=connect, store=store, source=source).run(
            mode=args.mode.upper(),
            world_id=args.world_id,
            simulation_run_id=args.simulation_run_id,
            branch_id=args.branch_id,
            page_size=args.page_size,
        )
    finally:
        core_client.close()
    print(json.dumps(report.__dict__, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
