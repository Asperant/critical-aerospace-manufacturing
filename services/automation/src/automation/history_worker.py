"""Temporal workflow history producer & runtime sync daemon (WP-AUTO-006)."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Mapping
from typing import Any

from temporalio.client import Client

from automation.history_producer import (
    PostgresApprovalAuditLookup,
    TemporalWorkflowHistoryProducer,
)
from automation.history_store import PostgresWorkflowHistoryStore, UpsertOutcome
from automation.temporal_activities import Clock
from automation.worker import build_worker
from automation.workflow import WorkflowActivities


async def run_sync_cycle(
    *,
    temporal_address: str,
    temporal_namespace: str,
    history_dsn: str,
    approval_audit_dsn: str | None = None,
    limit: int = 100,
) -> list[UpsertOutcome]:
    client = await Client.connect(temporal_address, namespace=temporal_namespace)
    store = PostgresWorkflowHistoryStore(history_dsn)
    approval_lookup = (
        PostgresApprovalAuditLookup(approval_audit_dsn) if approval_audit_dsn else None
    )
    producer = TemporalWorkflowHistoryProducer(
        client=client, store=store, approval_lookup=approval_lookup
    )
    return await producer.sync_recent_runs(limit=limit)


def build_runtime_worker(
    client: Client,
    *,
    task_queue: str,
    activities: WorkflowActivities,
    clock: Clock,
):
    """Build Temporal ProtectedActionWorkflow worker with deterministic history transition query."""
    return build_worker(
        client, task_queue=task_queue, activities=activities, clock=clock
    )


async def _run_daemon(
    *,
    temporal_address: str,
    temporal_namespace: str,
    history_dsn: str,
    approval_audit_dsn: str | None,
    poll_interval_seconds: float,
    once: bool,
) -> None:
    while True:
        await run_sync_cycle(
            temporal_address=temporal_address,
            temporal_namespace=temporal_namespace,
            history_dsn=history_dsn,
            approval_audit_dsn=approval_audit_dsn,
        )
        if once:
            return
        await asyncio.sleep(poll_interval_seconds)


def resolve_worker_config(environ: Mapping[str, str] = os.environ) -> dict[str, Any]:
    address = environ.get("CAP_TEMPORAL_ADDRESS", "").strip()
    dsn = environ.get("CAP_AUTOMATION_HISTORY_DSN", "").strip()
    if not address or not dsn:
        raise ValueError(
            "CAP_TEMPORAL_ADDRESS and CAP_AUTOMATION_HISTORY_DSN are required"
        )
    namespace = environ.get("CAP_TEMPORAL_NAMESPACE", "default").strip() or "default"
    approval_dsn = environ.get("CAP_APPROVAL_AUDIT_DSN", "").strip() or None
    poll_interval = float(
        environ.get("CAP_AUTOMATION_HISTORY_POLL_INTERVAL_SECONDS", "5.0")
    )
    return {
        "temporal_address": address,
        "temporal_namespace": namespace,
        "history_dsn": dsn,
        "approval_audit_dsn": approval_dsn,
        "poll_interval_seconds": poll_interval,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    try:
        cfg = resolve_worker_config(os.environ)
        asyncio.run(
            _run_daemon(
                temporal_address=str(cfg["temporal_address"]),
                temporal_namespace=str(cfg["temporal_namespace"]),
                history_dsn=str(cfg["history_dsn"]),
                approval_audit_dsn=cfg["approval_audit_dsn"],
                poll_interval_seconds=float(cfg["poll_interval_seconds"]),
                once=bool(args.once),
            )
        )
    except Exception as error:
        print(f"automation history worker failed: {error}", file=sys.stderr)
        return 2
    return 0


__all__ = [
    "build_runtime_worker",
    "main",
    "resolve_worker_config",
    "run_sync_cycle",
]


if __name__ == "__main__":
    raise SystemExit(main())
