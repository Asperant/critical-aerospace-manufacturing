"""WP-TEST-004: AV-SCEN-08 Twin projection loss and rebuild (RES-TWINREBUILD-001).

Real PostgreSQL 18 and NATS JetStream (disposable): Core commits events, the
live Twin consumer projects them, the projection rows are then destroyed
(simulated projection loss) and the real ``TwinRebuildJob`` replays Core's
retained outbox history (``EventHistoryQueryV1``, queried in-process; the
authenticated HTTP transport is covered by its own tests). A correct rebuild
reproduces the live projection fingerprint exactly; a later PARTIAL catch-up
and the live delivery of the same event afterwards must not duplicate any effect.

NFR-REC-008 (rebuild <= 60 min) is only judged at benchmark scale by the
RES-TWINREBUILD-001 drill in ``tools/recovery/twin_drill.py``; this CI-scale
report says NOT_JUDGED.
"""

# pyright: reportMissingImports=false, reportUnknownArgumentType=false, reportUnknownMemberType=false, reportUnknownParameterType=false, reportUnknownVariableType=false

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Iterator, Mapping
from typing import Any

import nats
import psycopg
import pytest
from manufacturing_core.event_history_v1 import (
    EventHistoryCursorV1,
    EventHistoryQueryV1,
    EventHistoryRequestV1,
)
from manufacturing_core.outbox import OutboxRelay
from operational_twin.postgres_projection import PostgresProjectionStore
from operational_twin.rebuild import RebuildMode, RebuildReport, TwinRebuildJob
from psycopg.rows import DictRow

from ci.integration.test_av_scenarios import (
    WORLD,
    Lane,
    connect_dict,
    disposable_nats,
    write_report,
)
from ci.integration.test_core_outbox_twin import (
    OutboxTwinDatabase,
    core_hold_outbox_record,
)

pytest_plugins = ("ci.integration.test_core_outbox_twin",)
pytestmark = pytest.mark.integration

BRANCH = "PRIMARY"
RUN = "AV-SCEN-08-RUN"


class CoreHistorySource:
    """In-process Core event-history pages over the retained outbox."""

    def __init__(self, core_dsn: str) -> None:
        self.core_dsn = core_dsn

    def pages(
        self,
        *,
        world_id: str,
        simulation_run_id: str,
        branch_id: str,
        limit: int,
        after_event_id: str | None,
    ) -> Iterator[Mapping[str, Any]]:
        cursor: EventHistoryCursorV1 | None = None
        with connect_dict(self.core_dsn) as connection:
            while True:
                request = EventHistoryRequestV1(
                    contract_version="core.event-history.v1",
                    world_id=world_id,
                    simulation_run_id=simulation_run_id,
                    branch_id=branch_id,
                    limit=limit,
                    after_event_id=after_event_id if cursor is None else None,
                    cursor=cursor,
                )
                with connection.transaction():
                    page = EventHistoryQueryV1(connection).read(request)
                yield page
                if not page["has_more"]:
                    return
                cursor = EventHistoryCursorV1.model_validate(page["next_cursor"])


def fingerprint(database: OutboxTwinDatabase) -> tuple[int, str]:
    with connect_dict(database.admin_dsn) as connection:
        row = connection.execute(
            "SELECT count(*) AS n, md5(coalesce(string_agg(aggregate_type || chr(31) || "
            "aggregate_id || chr(31) || aggregate_version::text || chr(31) || state::text, "
            "chr(30) ORDER BY aggregate_type, aggregate_id), '')) AS digest "
            "FROM twin.projection_entity WHERE world_id = %s AND branch_id = %s",
            (WORLD, BRANCH),
        ).fetchone()
    assert row is not None
    return int(row["n"]), str(row["digest"])


def destroy_projection(database: OutboxTwinDatabase) -> int:
    with connect_dict(database.admin_dsn) as connection, connection.transaction():
        cursor = connection.execute(
            "DELETE FROM twin.projection_entity WHERE world_id = %s AND branch_id = %s",
            (WORLD, BRANCH),
        )
        return cursor.rowcount


def rebuild(
    database: OutboxTwinDatabase, lane: Lane, mode: RebuildMode
) -> RebuildReport:
    def connect() -> psycopg.Connection[DictRow]:
        return connect_dict(database.twin_runtime_dsn)

    job = TwinRebuildJob(
        connect=connect,
        store=PostgresProjectionStore(lane.scope),
        source=CoreHistorySource(database.core_runtime_dsn),
    )
    return job.run(mode=mode, world_id=WORLD, simulation_run_id=RUN, branch_id=BRANCH)


def test_av_scen_08_twin_projection_loss_and_rebuild(
    outbox_twin_dsn: OutboxTwinDatabase,
) -> None:
    asyncio.run(_scen_08(outbox_twin_dsn))


async def _scen_08(database: OutboxTwinDatabase) -> None:
    suffixes = ["1", "2", "3", "4", "5"]
    late = "6"
    async with disposable_nats() as (_, url):
        nc = await nats.connect(url, connect_timeout=5)
        lane = Lane(database, nc)
        subscription = None
        try:
            await lane.create()
            subscription = await lane.bind()
            for suffix in suffixes:
                core_hold_outbox_record(database.core_runtime_dsn, suffix)
            with connect_dict(database.core_runtime_dsn) as connection:
                relayed = await OutboxRelay(connection).publish_pending_async(
                    lane.publisher()
                )
            live = await lane.drain(subscription, deadline_s=60)
            live_print = fingerprint(database)

            destroyed = destroy_projection(database)
            lost_print = fingerprint(database)
            full = await asyncio.to_thread(rebuild, database, lane, "FULL")
            rebuilt_print = fingerprint(database)

            core_hold_outbox_record(database.core_runtime_dsn, late)
            with connect_dict(database.core_runtime_dsn) as connection:
                relayed += await OutboxRelay(connection).publish_pending_async(
                    lane.publisher()
                )
            partial = await asyncio.to_thread(rebuild, database, lane, "PARTIAL")
            caught_up_print = fingerprint(database)
            redelivered: Counter[str] = await lane.drain(subscription, deadline_s=60)
            final_print = fingerprint(database)
            applied = lane.applied()
            projected = lane.projected([f"LOT-OUTBOX-{s}" for s in [*suffixes, late]])
        finally:
            if subscription is not None:
                await subscription.close()
            await lane.cleanup()
            await nc.close()
    committed = len(suffixes) + 1
    counters = {
        "core_effects_committed": committed,
        "relayed": relayed,
        "live_outcomes": dict(live),
        "live_entities": live_print[0],
        "entities_destroyed": destroyed,
        "entities_after_loss": lost_print[0],
        "full_rebuild": {
            "seen": full.events_seen,
            "applied": full.events_applied,
            "seconds": round(full.elapsed_seconds, 3),
        },
        "rebuilt_entities": rebuilt_print[0],
        "partial_catch_up": {
            "seen": partial.events_seen,
            "applied": partial.events_applied,
            "checkpoint_event_id": partial.checkpoint_event_id,
            "seconds": round(partial.elapsed_seconds, 3),
        },
        "live_redelivery_outcomes": dict(redelivered),
        "applied_events": applied,
        "projected_lots": projected,
        "duplicated_effects": applied - committed,
    }
    checks = {
        "live_projection_complete": live.get("PROCESSED", 0) == len(suffixes)
        and live_print[0] > 0,
        "projection_actually_lost": destroyed == live_print[0] and lost_print[0] == 0,
        "full_rebuild_replays_core_history": full.events_seen == len(suffixes)
        and full.events_applied == len(suffixes),
        "rebuild_reproduces_live_fingerprint": rebuilt_print == live_print,
        "partial_catch_up_from_checkpoint": partial.checkpoint_event_id is not None
        and partial.events_applied == 1,
        # The rebuild records the event in twin.applied_event, not in the live
        # consumer's message ledger, so the ledger may report PROCESSED; the
        # projection must still treat it as already applied (no effect).
        "late_live_delivery_acked_once": sum(redelivered.values()) == 1,
        "redelivery_changes_nothing": final_print == caught_up_print,
        "no_duplicated_effect": applied == committed,
        "no_lost_event": projected == committed,
    }
    report = write_report(
        "AV-SCEN-08",
        ["RES-TWINREBUILD-001", "TEST-TWIN-PROJECTION"],
        "Twin projection rows destroyed; FULL rebuild from Core history, then PARTIAL catch-up and live redelivery",
        {
            "events": committed,
            "history_source": "EventHistoryQueryV1 in-process (HTTP/auth not exercised)",
        },
        counters,
        checks,
        {
            "NFR-REC-008": {
                "verdict": "NOT_JUDGED",
                "reason": "CI scale; benchmark-scale rebuild is tools/recovery/twin_drill.py --benchmark-dataset",
                "requirement": "full Twin rebuild <= 60 min",
            }
        },
    )
    assert report["result"] == "PASS", report
