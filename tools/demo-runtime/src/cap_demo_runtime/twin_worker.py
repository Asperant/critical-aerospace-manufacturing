from __future__ import annotations

import asyncio
import logging
import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import nats
import psycopg
from cap_event_consumer.consumer import DeliveryContext
from cap_event_consumer.dead_letter import DeadLetterQueue
from cap_event_consumer.jetstream import Binding, JetStreamConsumer
from cap_event_consumer.ledger import ProcessedMessageLedger
from cap_observability.telemetry import configure
from nats.errors import Error as NatsError
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import DeliverPolicy
from opentelemetry import metrics
from opentelemetry.metrics import Observation
from operational_twin.core_facility_snapshot_http import CoreFacilitySnapshotHttpSource
from operational_twin.facility_snapshot import (
    FacilitySnapshotError,
    FacilitySnapshotStore,
    reconcile_current_facility_snapshot,
)
from operational_twin.freshness import ProjectionFreshnessMonitor
from operational_twin.nats_consumer import build_consumer
from operational_twin.postgres_projection import PostgresProjectionStore
from operational_twin.projector import ProjectionState, Projector
from psycopg.rows import DictRow, dict_row

from .config import Settings
from .service_auth import twin_core_facility_query_credentials

logger = logging.getLogger("digital-twin-service.facility-snapshot")


def _is_current_reconciliation(current: Any, simulator_row: Any) -> bool:
    return bool(
        current is not None
        and current["simulation_run_id"] == simulator_row["simulation_run_id"]
        and current["projection_status"] == "FRESH"
        and current["freshness_status"] == "FRESH"
        and current["completeness_status"] == "COMPLETE"
        and current["freshness_bound_current"] is True
    )


def _connect(settings: Settings) -> psycopg.Connection[DictRow]:
    return psycopg.Connection[DictRow].connect(
        settings.pg_dsn, row_factory=dict_row, connect_timeout=10
    )


async def run() -> None:
    settings = Settings.from_env()
    telemetry = configure("digital-twin-service", "0.1.0")

    def connect() -> psycopg.Connection[Any]:
        return _connect(settings)

    projection_store = PostgresProjectionStore(settings.consumer_scope)
    facility_store = FacilitySnapshotStore()
    projector = Projector(ProjectionState(settings.world_id, settings.branch_id))
    freshness = ProjectionFreshnessMonitor(
        connect=connect,
        projection_store=projection_store,
        projector=projector,
    )
    metrics.get_meter("digital-twin-service").create_observable_gauge(
        "twin_event_lag",
        callbacks=[lambda _options: [Observation(freshness.event_lag)]],
        unit="{event}",
        description="Pending and unacknowledged JetStream events for the Twin durable",
    )

    async def on_disconnected() -> None:
        await asyncio.to_thread(freshness.observe, connected=False)

    nc = await nats.connect(settings.nats_url, disconnected_cb=on_disconnected)
    js = nc.jetstream()
    consumer = build_consumer(
        ledger=ProcessedMessageLedger("twin_consumer"),
        scope=settings.consumer_scope,
        connect=connect,
        projector=projector,
        projection_store=projection_store,
        expected_world_id=settings.world_id,
        expected_branch_id=settings.branch_id,
        freshness_is_degraded=freshness.is_degraded,
    )
    # WP-EVT-004 / FR-EVT-010: a poison or retry-exhausted event is quarantined
    # (and ACKed only after its row commits) instead of crash-looping the worker
    # until JetStream stops redelivering it. See `twin-dead-letters`.
    dead_letters = DeadLetterQueue("twin_consumer")
    consumer.dead_letters = dead_letters

    def dead_letter_depth(_options: object) -> list[Observation]:
        try:
            with connect() as connection:
                health = dead_letters.health(connection, settings.consumer_scope)
        except psycopg.Error:
            return []
        return [Observation(int(health["depth"]))]  # type: ignore[call-overload]

    metrics.get_meter("digital-twin-service").create_observable_gauge(
        "twin_dead_letter_depth",
        callbacks=[dead_letter_depth],
        unit="{event}",
        description="Quarantined Twin consumer deliveries awaiting re-drive (alert > 0)",
    )

    core_client = httpx.Client(base_url=settings.core_url, timeout=5.0)
    core_source = CoreFacilitySnapshotHttpSource(
        client=core_client,
        credentials=twin_core_facility_query_credentials(),
        core_audience="manufacturing-core",
        allow_private_internal_http=(
            settings.core_private_internal_http
            and os.environ.get("CAP_ENVIRONMENT_CLASS") == "DEMO"
        ),
    )

    def reconcile_latest_simulator_snapshot() -> None:
        with connect() as connection:
            row = connection.execute(
                "SELECT world_id, simulation_run_id, branch_id, state_revision "
                "FROM simulator.physical_state_snapshot "
                "WHERE world_id=%s AND branch_id=%s "
                "ORDER BY captured_at DESC, simulation_time DESC LIMIT 1",
                (settings.world_id, settings.branch_id),
            ).fetchone()
        if row is None:
            return
        with connect() as connection:
            current = connection.execute(
                "SELECT simulation_run_id, projection_status, freshness_status, "
                "completeness_status, "
                "(document #>> '{freshness,valid_until}')::timestamptz > now() "
                "AS freshness_bound_current "
                "FROM twin.facility_snapshot WHERE world_id=%s AND branch_id=%s",
                (settings.world_id, settings.branch_id),
            ).fetchone()
        if _is_current_reconciliation(current, row):
            return
        correlation_id = uuid.uuid4().hex
        try:
            result = reconcile_current_facility_snapshot(
                store=facility_store,
                source=core_source,
                connect=connect,
                world_id=row["world_id"],
                branch_id=row["branch_id"],
                simulation_run_id=row["simulation_run_id"],
                correlation_id=correlation_id,
                causation_id=None,
                trace_id=correlation_id,
            )
            logger.info(
                "Twin facility snapshot reconciled",
                extra={
                    "world_id": row["world_id"],
                    "simulation_run_id": row["simulation_run_id"],
                    "simulator_state_revision": row["state_revision"],
                    "result": result,
                },
            )
        except FacilitySnapshotError as exc:
            logger.warning(
                "Twin facility snapshot reconciliation unavailable",
                extra={
                    "world_id": row["world_id"],
                    "simulation_run_id": row["simulation_run_id"],
                    "simulator_state_revision": row["state_revision"],
                    "error_code": exc.code,
                },
            )

    subscription = await JetStreamConsumer.bind(
        js,
        Binding(
            stream=settings.stream,
            subject=settings.subject,
            durable=settings.durable,
            ack_wait=30,
            max_deliver=10,
            deliver_policy=DeliverPolicy.ALL,
        ),
        consumer,
        DeliveryContext(),
        ack_timeout=5,
    )

    async def observe_freshness() -> None:
        # A supported operator rebuild may complete in a separate process. Keep
        # the worker's in-memory health state aligned with the durable projection.
        with connect() as connection, connection.transaction():
            projector.state = projection_store.restore_projector(
                connection,
                world_id=settings.world_id,
                branch_id=settings.branch_id,
            ).state
        if not nc.is_connected:
            await asyncio.to_thread(freshness.observe, connected=False)
            return
        info = await js.consumer_info(settings.stream, settings.durable)
        await asyncio.to_thread(
            freshness.observe,
            connected=True,
            pending=info.num_pending,
            ack_pending=info.num_ack_pending,
        )

    try:
        await observe_freshness()
        await asyncio.to_thread(reconcile_latest_simulator_snapshot)
        Path("/tmp/cap-demo-twin.ready").touch()
        while True:
            try:
                await subscription.receive_once(timeout=0.5)
            except NatsTimeoutError:
                pass
            except NatsError:
                if not nc.is_connected:
                    await asyncio.to_thread(freshness.observe, connected=False)
                    await asyncio.sleep(0.25)
                    continue
                raise
            await asyncio.to_thread(reconcile_latest_simulator_snapshot)
            try:
                await observe_freshness()
            except NatsError:
                if not nc.is_connected:
                    await asyncio.to_thread(freshness.observe, connected=False)
                    await asyncio.sleep(0.25)
                    continue
                raise
    finally:
        await subscription.close()
        await nc.drain()
        core_client.close()
        telemetry.shutdown()


if __name__ == "__main__":
    asyncio.run(run())
