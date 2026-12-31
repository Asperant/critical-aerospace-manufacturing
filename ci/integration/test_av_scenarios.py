"""WP-TEST-004: AV-SCEN-05/06/07 scenario drivers with correctness counters.

Slice exercised (real PostgreSQL 18, real NATS JetStream in a disposable
container, real Core outbox and Twin consumer code): Core outbox -> JetStream ->
durable Twin projection. Each scenario writes a ``cap.av-scenario-report/v1``
record to ``$CAP_SCENARIO_REPORT_DIR`` when that is set.

* AV-SCEN-05 (RES-DUP-001): cross-aggregate order reversal plus a duplicate of
  every event under a new broker message id (bypassing JetStream dedupe), so
  the consumer itself must absorb at-least-once delivery.
* AV-SCEN-06 (RES-WORKER-001): the Twin worker process is SIGKILLed after its
  projection transaction committed but before the ACK; a restarted consumer
  receives the redelivery.
* AV-SCEN-07 (RES-BROKER-001, NFR-REL-006): the broker is stopped for
  ``CAP_SCENARIO_BROKER_OUTAGE_S`` seconds (default 5) while Core keeps
  committing; the real ``OutboxRelay`` then drains Core and the consumer drains
  JetStream. The 15-minute drain bound is only judged for an outage of at least
  300 s under a bound WorkloadProfile; otherwise the report says NOT_JUDGED.

Workflow restart without duplicate protected effects (FR-AUTO-006) is the
Automation slice in services/automation/tests/test_temporal_restart.py; Twin
rebuild (AV-SCEN-08) is the RES-TWINREBUILD-001 drill in tools/recovery.
"""

# pyright: reportMissingImports=false, reportUnknownArgumentType=false, reportUnknownMemberType=false, reportUnknownParameterType=false, reportUnknownVariableType=false, reportOptionalMemberAccess=false

from __future__ import annotations

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import nats
import psycopg
import pytest
from cap_event_consumer.consumer import DeliveryContext
from cap_event_consumer.jetstream import Binding, JetStreamConsumer
from cap_event_consumer.ledger import ProcessedMessageLedger
from manufacturing_core.outbox import OutboxRecord, OutboxRelay, OutboxRepository
from manufacturing_core.outbox_publisher import JetStreamOutboxPublisher
from nats.aio.client import Client as NatsClient
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import DeliverPolicy
from operational_twin.nats_consumer import build_consumer
from operational_twin.postgres_projection import PostgresProjectionStore
from operational_twin.projector import ProjectionState, Projector
from psycopg.rows import DictRow, dict_row

from ci.integration.test_core_outbox_twin import (
    OutboxTwinDatabase,
    core_hold_outbox_record,
)

pytest_plugins = ("ci.integration.test_core_outbox_twin",)
pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
WORLD = "OUTBOX-TEST-WORLD"
REPORT_SCHEMA = "cap.av-scenario-report/v1"
SLICE = "Core outbox -> JetStream -> durable Twin projection consumer"
DRAIN_BOUND_S = 900
FORMAL_OUTAGE_S = 300


def connect_dict(dsn: str) -> psycopg.Connection[DictRow]:
    return cast(
        psycopg.Connection[DictRow],
        psycopg.connect(dsn, row_factory=cast(Any, dict_row)),
    )


def _revision() -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "UNKNOWN"


def write_report(
    scenario: str,
    verification: Sequence[str],
    fault: str,
    parameters: dict[str, Any],
    counters: dict[str, Any],
    checks: dict[str, bool],
    verdicts: dict[str, dict[str, str]] | None = None,
    slice_name: str = SLICE,
) -> dict[str, Any]:
    report = {
        "schema": REPORT_SCHEMA,
        "scenario": scenario,
        "verification": list(verification),
        "slice": slice_name,
        "fault": fault,
        "parameters": parameters,
        "counters": counters,
        "checks": checks,
        "verdicts": verdicts or {},
        "result": "PASS" if all(checks.values()) else "FAIL",
        "source_revision": _revision(),
        "environment_class": os.environ.get("CAP_ENVIRONMENT_CLASS") or "CI",
        "generated_at": datetime.now(UTC).isoformat(),
    }
    target = os.environ.get("CAP_SCENARIO_REPORT_DIR")
    if target:
        path = Path(target) / f"{scenario}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    return report


async def wait_for_broker(url: str, *, timeout_s: float = 30.0) -> None:
    """Block until a (re)started container accepts NATS connections."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            probe = await nats.connect(url, connect_timeout=1, allow_reconnect=False)
        except Exception:
            if time.monotonic() > deadline:
                raise
            await asyncio.sleep(0.2)
        else:
            await probe.close()
            return


@asynccontextmanager
async def disposable_nats() -> AsyncIterator[tuple[str, str]]:
    name = f"cap-test004-{uuid.uuid4().hex[:12]}"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    subprocess.run(
        [
            "docker",
            "run",
            "--detach",
            "--name",
            name,
            "--publish",
            f"127.0.0.1:{port}:4222",
            os.environ.get("CI_NATS_IMAGE", "nats:2.10.22-alpine"),
            "-js",
            "-sd",
            "/data",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    try:
        url = f"nats://127.0.0.1:{port}"
        await wait_for_broker(url)
        yield name, url
    finally:
        subprocess.run(
            ["docker", "rm", "--force", name],
            check=False,
            capture_output=True,
            timeout=30,
        )


@dataclass
class Lane:
    database: OutboxTwinDatabase
    nc: NatsClient
    stream: str = field(default_factory=lambda: f"AV_{uuid.uuid4().hex[:10].upper()}")
    subject: str = field(default_factory=lambda: f"cap.av.{uuid.uuid4().hex[:10]}")
    durable: str = field(default_factory=lambda: f"av-{uuid.uuid4().hex[:10]}")

    @property
    def scope(self) -> str:
        return self.durable

    @property
    def js(self) -> Any:
        return self.nc.jetstream()

    async def create(self) -> None:
        await self.js.add_stream(name=self.stream, subjects=[self.subject])

    def publisher(self) -> JetStreamOutboxPublisher:
        return JetStreamOutboxPublisher(self.js, self.stream, self.subject)

    async def bind(self) -> JetStreamConsumer:
        consumer = build_consumer(
            ledger=ProcessedMessageLedger("twin_consumer"),
            scope=self.scope,
            connect=lambda: connect_dict(self.database.twin_runtime_dsn),
            projector=Projector(ProjectionState(WORLD)),
            projection_store=PostgresProjectionStore(self.scope),
            expected_world_id=WORLD,
            freshness_is_degraded=lambda: False,
        )
        return await JetStreamConsumer.bind(
            self.js,
            Binding(
                stream=self.stream,
                subject=self.subject,
                durable=self.durable,
                ack_wait=2,
                max_deliver=10,
                deliver_policy=DeliverPolicy.ALL,
            ),
            consumer,
            DeliveryContext(),
            ack_timeout=5,
        )

    async def drain(
        self, subscription: JetStreamConsumer, *, deadline_s: float
    ) -> Counter[str]:
        outcomes: Counter[str] = Counter()
        deadline = time.monotonic() + deadline_s
        while time.monotonic() < deadline:
            info = await self.js.consumer_info(self.stream, self.durable)
            if info.num_pending == 0 and info.num_ack_pending == 0:
                return outcomes
            with suppress(NatsTimeoutError):
                outcome = await subscription.receive_once(timeout=2)
                outcomes[outcome.name] += 1
        raise AssertionError(f"{self.stream}: backlog did not drain in {deadline_s}s")

    def applied(self) -> int:
        with connect_dict(self.database.admin_dsn) as connection:
            row = connection.execute(
                "SELECT count(*) AS n FROM twin.applied_event WHERE consumer_scope = %s",
                (self.scope,),
            ).fetchone()
        return int(row["n"]) if row else 0

    def projected(self, lots: Sequence[str]) -> int:
        with connect_dict(self.database.admin_dsn) as connection:
            row = connection.execute(
                "SELECT count(DISTINCT aggregate_id) AS n FROM twin.projection_entity "
                "WHERE world_id = %s AND aggregate_id = ANY(%s)",
                (WORLD, list(lots)),
            ).fetchone()
        return int(row["n"]) if row else 0

    def mark_published(self, records: Sequence[OutboxRecord]) -> None:
        with (
            connect_dict(self.database.core_runtime_dsn) as connection,
            connection.transaction(),
        ):
            for record in records:
                OutboxRepository(connection).mark_published(record.outbox_id)

    async def cleanup(self) -> None:
        with suppress(Exception):
            await self.js.delete_stream(self.stream)


def _lots(suffixes: Sequence[str]) -> list[str]:
    return [f"LOT-OUTBOX-{s}" for s in suffixes]


# ------------------------------------------------------------ AV-SCEN-05 ---


def test_av_scen_05_duplicate_and_reordered_delivery(
    outbox_twin_dsn: OutboxTwinDatabase,
) -> None:
    asyncio.run(_scen_05(outbox_twin_dsn))


async def _scen_05(database: OutboxTwinDatabase) -> None:
    suffixes = ["1", "2", "3", "4"]
    async with disposable_nats() as (_, url):
        nc = await nats.connect(url, connect_timeout=5)
        lane = Lane(database, nc)
        subscription: JetStreamConsumer | None = None
        try:
            await lane.create()
            records = [
                core_hold_outbox_record(database.core_runtime_dsn, s) for s in suffixes
            ]
            publisher = lane.publisher()
            acks = [
                await publisher.publish(r) for r in reversed(records)
            ]  # order reversed
            lane.mark_published(records)
            for ack in acks:  # every event again under a new broker message id
                original = await lane.js.get_msg(lane.stream, ack.seq)
                headers = dict(original.headers or {})
                headers["Nats-Msg-Id"] = f"{headers.get('Nats-Msg-Id', ack.seq)}-dup"
                await lane.js.publish(
                    lane.subject, original.data, stream=lane.stream, headers=headers
                )
            info = await lane.js.stream_info(lane.stream)
            subscription = await lane.bind()
            outcomes = await lane.drain(subscription, deadline_s=60)
            applied, projected = lane.applied(), lane.projected(_lots(suffixes))
        finally:
            if subscription is not None:
                await subscription.close()
            await lane.cleanup()
            await nc.close()
    counters = {
        "unique_events": len(records),
        "messages_in_stream": info.state.messages,
        "duplicates_injected": len(acks),
        "outcomes": dict(outcomes),
        "applied_events": applied,
        "projected_lots": projected,
        "duplicated_effects": applied - len(records),
        "lost_events": len(records) - projected,
    }
    checks = {
        "every_duplicate_reached_the_consumer": info.state.messages == 2 * len(records),
        "each_event_processed_once": outcomes.get("PROCESSED", 0) == len(records),
        "each_duplicate_absorbed": outcomes.get("DUPLICATE", 0) == len(acks),
        "no_duplicated_effect": applied == len(records),
        "no_lost_event": projected == len(records),
    }
    report = write_report(
        "AV-SCEN-05",
        ["RES-DUP-001", "TEST-EVT-CONSUMER-IDEMP"],
        "cross-aggregate order reversal + one duplicate per event under a new Nats-Msg-Id",
        {"events": len(records)},
        counters,
        checks,
    )
    assert report["result"] == "PASS", report


# ------------------------------------------------------------ AV-SCEN-06 ---


def test_av_scen_06_worker_killed_between_commit_and_ack(
    outbox_twin_dsn: OutboxTwinDatabase, tmp_path: Path
) -> None:
    asyncio.run(_scen_06(outbox_twin_dsn, tmp_path))


async def _wait_file(
    path: Path, process: subprocess.Popen[bytes], timeout: float
) -> None:
    deadline = time.monotonic() + timeout
    while not path.exists():
        if process.poll() is not None:
            raise AssertionError(f"worker exited early with {process.returncode}")
        if time.monotonic() > deadline:
            raise AssertionError(f"{path.name} not written in {timeout}s")
        await asyncio.sleep(0.1)


async def _scen_06(database: OutboxTwinDatabase, tmp: Path) -> None:
    suffixes = ["5", "6"]
    async with disposable_nats() as (_, url):
        nc = await nats.connect(url, connect_timeout=5)
        lane = Lane(database, nc)
        subscription: JetStreamConsumer | None = None
        worker: subprocess.Popen[bytes] | None = None
        try:
            await lane.create()
            first = core_hold_outbox_record(database.core_runtime_dsn, suffixes[0])
            await lane.publisher().publish(first)
            lane.mark_published([first])
            marker = tmp / "crash.marker"
            worker_log = (tmp / "worker.log").open("wb")
            worker = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "ci.integration.av_scenario_worker",
                    "--nats",
                    url,
                    "--stream",
                    lane.stream,
                    "--subject",
                    lane.subject,
                    "--durable",
                    lane.durable,
                    "--scope",
                    lane.scope,
                    "--twin-dsn",
                    database.twin_runtime_dsn,
                    "--marker",
                    str(marker),
                    "--crash-after-commit",
                ],
                cwd=ROOT,
                stdout=subprocess.DEVNULL,
                stderr=worker_log,
            )
            worker_log.close()  # the child keeps its own descriptor
            await _wait_file(marker, worker, 60)
            applied_at_crash = lane.applied()
            worker.send_signal(signal.SIGKILL)
            worker.wait(timeout=10)
            info = await lane.js.consumer_info(lane.stream, lane.durable)
            unacked_after_crash = info.num_ack_pending + info.num_pending
            subscription = await lane.bind()  # the restarted consumer
            outcomes = await lane.drain(subscription, deadline_s=60)
            second = core_hold_outbox_record(database.core_runtime_dsn, suffixes[1])
            await lane.publisher().publish(second)
            lane.mark_published([second])
            outcomes.update(await lane.drain(subscription, deadline_s=60))
            applied, projected = lane.applied(), lane.projected(_lots(suffixes))
        finally:
            if worker is not None and worker.poll() is None:
                worker.kill()
                worker.wait(timeout=10)
            if subscription is not None:
                await subscription.close()
            await lane.cleanup()
            await nc.close()
    counters = {
        "worker_kills": 1,
        "worker_exit_code": worker.returncode,
        "applied_at_crash": applied_at_crash,
        "unacked_after_crash": unacked_after_crash,
        "outcomes_after_restart": dict(outcomes),
        "applied_events": applied,
        "projected_lots": projected,
        "duplicated_effects": applied - len(suffixes),
    }
    checks = {
        "killed_inside_commit_before_ack": applied_at_crash == 1
        and unacked_after_crash == 1,
        "worker_died_by_sigkill": worker.returncode == -signal.SIGKILL,
        "redelivery_absorbed_as_duplicate": outcomes.get("DUPLICATE", 0) == 1,
        "processing_continues_after_restart": outcomes.get("PROCESSED", 0) == 1,
        "no_duplicated_effect": applied == len(suffixes),
        "no_lost_event": projected == len(suffixes),
    }
    report = write_report(
        "AV-SCEN-06",
        ["RES-WORKER-001", "TEST-EVT-CONSUMER-IDEMP"],
        "SIGKILL of the Twin worker process after projection commit, before ACK",
        {"events": len(suffixes), "ack_wait_s": 2},
        counters,
        checks,
    )
    assert report["result"] == "PASS", report


# ------------------------------------------------------------ AV-SCEN-07 ---


def test_av_scen_07_broker_interruption_and_drain(
    outbox_twin_dsn: OutboxTwinDatabase,
) -> None:
    asyncio.run(_scen_07(outbox_twin_dsn))


async def _scen_07(database: OutboxTwinDatabase) -> None:
    outage_s = float(os.environ.get("CAP_SCENARIO_BROKER_OUTAGE_S", "5"))
    before, during = ["7"], ["8", "9", "10"]
    reconnected = asyncio.Event()

    async def on_reconnect() -> None:
        reconnected.set()

    async with disposable_nats() as (name, url):
        nc = await nats.connect(
            url,
            connect_timeout=5,
            max_reconnect_attempts=-1,
            reconnect_time_wait=0.2,
            reconnected_cb=on_reconnect,
        )
        lane = Lane(database, nc)
        subscription: JetStreamConsumer | None = None
        try:
            await lane.create()
            subscription = await lane.bind()
            relay_publisher = lane.publisher()
            core_hold_outbox_record(database.core_runtime_dsn, before[0])
            with connect_dict(database.core_runtime_dsn) as connection:
                relayed_before = await OutboxRelay(connection).publish_pending_async(
                    relay_publisher
                )
            await lane.drain(subscription, deadline_s=30)

            subprocess.run(
                ["docker", "stop", "--time", "1", name],
                check=True,
                capture_output=True,
                timeout=60,
            )
            stopped = time.monotonic()
            committed_during = [
                core_hold_outbox_record(database.core_runtime_dsn, s) for s in during
            ]
            with connect_dict(database.core_runtime_dsn) as connection:
                relayed_during = await OutboxRelay(connection).publish_pending_async(
                    relay_publisher
                )
            await asyncio.sleep(max(0.0, outage_s - (time.monotonic() - stopped)))
            outage = time.monotonic() - stopped
            subprocess.run(
                ["docker", "start", name], check=True, capture_output=True, timeout=60
            )
            restored = time.monotonic()
            await asyncio.wait_for(reconnected.wait(), timeout=60)

            relayed_after = 0
            while True:  # the relay retries until Core has no pending rows
                with connect_dict(database.core_runtime_dsn) as connection:
                    relayed_after += await OutboxRelay(
                        connection
                    ).publish_pending_async(relay_publisher)
                    with connection.transaction():
                        pending = OutboxRepository(connection).pending()
                if not [
                    p
                    for p in pending
                    if p.outbox_id in {r.outbox_id for r in committed_during}
                ]:
                    break
                if time.monotonic() - restored > DRAIN_BOUND_S:
                    raise AssertionError("Core outbox did not drain")
                await asyncio.sleep(0.5)
            outcomes = await lane.drain(subscription, deadline_s=DRAIN_BOUND_S)
            drain_s = time.monotonic() - restored
            applied = lane.applied()
            projected = lane.projected(_lots(before + during))
        finally:
            if subscription is not None:
                await subscription.close()
            await lane.cleanup()
            with suppress(Exception):
                await nc.close()
    committed = len(before) + len(during)
    formal = outage >= FORMAL_OUTAGE_S and bool(os.environ.get("CAP_WORKLOAD_PROFILE"))
    reasons = []
    if outage < FORMAL_OUTAGE_S:
        reasons.append(f"outage {outage:.0f}s < {FORMAL_OUTAGE_S}s")
    if not os.environ.get("CAP_WORKLOAD_PROFILE"):
        reasons.append("no WorkloadProfile bound (WP-NORMAL required)")
    within = drain_s <= DRAIN_BOUND_S and applied == committed
    verdict = (
        {
            "verdict": "PASS" if within else "FAIL",
            "requirement": "drain <= 15 min, no committed Core effect lost",
        }
        if formal
        else {
            "verdict": "NOT_JUDGED",
            "observed": "WITHIN_BOUND" if within else "FAIL",
            "reason": "; ".join(reasons),
            "requirement": "drain <= 15 min, no committed Core effect lost",
        }
    )
    counters = {
        "outage_seconds": round(outage, 3),
        "core_effects_committed": committed,
        "committed_during_outage": len(during),
        "relayed_before": relayed_before,
        "relayed_during_outage": relayed_during,
        "relayed_after_restore": relayed_after,
        "drain_seconds": round(drain_s, 3),
        "outcomes_after_restore": dict(outcomes),
        "applied_events": applied,
        "projected_lots": projected,
        "lost_core_effects": committed - projected,
        "duplicated_effects": applied - committed,
    }
    checks = {
        "nothing_published_while_broker_down": relayed_during == 0,
        "relay_drained_core_after_restore": relayed_after == len(during),
        "no_lost_committed_effect": projected == committed,
        "no_duplicated_effect": applied == committed,
        "drained_within_bound": drain_s <= DRAIN_BOUND_S,
    }
    report = write_report(
        "AV-SCEN-07",
        ["RES-BROKER-001"],
        f"broker container stopped for {outage:.0f}s while Core keeps committing",
        {"outage_target_s": outage_s, "drain_bound_s": DRAIN_BOUND_S},
        counters,
        checks,
        {"NFR-REL-006": verdict},
    )
    assert report["result"] == "PASS", report
