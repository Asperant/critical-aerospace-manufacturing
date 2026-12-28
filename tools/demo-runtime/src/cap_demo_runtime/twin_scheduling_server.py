"""Production composition for the authenticated Twin SchedulingSnapshot API."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import psycopg
from cap_observability.telemetry import configure
from fastapi import FastAPI
from operational_twin.core_scheduling_facts_http import (
    CoreSchedulingFactsHttpSource,
)
from operational_twin.scheduling_snapshot import (
    SCHEDULING_SNAPSHOT_READ,
    TwinQueryAPI,
)
from operational_twin.scheduling_snapshot_provider import (
    PostgresSchedulingSnapshotProvider,
)
from psycopg.rows import DictRow, dict_row

from .config import Settings
from .service_auth import (
    twin_core_scheduling_facts_credentials,
    twin_scheduling_snapshot_verifier,
)
from .twin_scheduling_api import create_twin_scheduling_snapshot_app


def create_app():
    """Build the authenticated API over durable Twin projections."""
    configure("digital-twin-service", "0.1.0")
    settings = Settings.from_env()
    client = httpx.Client(base_url=settings.core_url, timeout=5.0)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            client.close()

    def connect() -> psycopg.Connection[DictRow]:
        return psycopg.Connection[DictRow].connect(
            settings.pg_dsn, row_factory=dict_row, connect_timeout=10
        )

    core_source = CoreSchedulingFactsHttpSource(
        client=client,
        credentials=twin_core_scheduling_facts_credentials(),
        core_audience="manufacturing-core",
        allow_private_internal_http=(
            settings.core_private_internal_http
            and os.environ.get("CAP_ENVIRONMENT_CLASS") == "DEMO"
        ),
    )
    provider = PostgresSchedulingSnapshotProvider(
        connect=connect,
        core_source=core_source,
        world_id=settings.world_id,
        branch_id=settings.branch_id,
    )
    api = TwinQueryAPI(
        provider,
        consumer_scopes={"cap-ai-intelligence": frozenset({SCHEDULING_SNAPSHOT_READ})},
    )
    app = create_twin_scheduling_snapshot_app(
        api=api,
        token_verifier=twin_scheduling_snapshot_verifier(),
        expected_audience="digital-twin-service",
        lifespan=lifespan,
    )
    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "cap_demo_runtime.twin_scheduling_server:create_app",
        factory=True,
        host="0.0.0.0",
        port=8083,
    )
