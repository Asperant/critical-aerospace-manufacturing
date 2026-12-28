"""TEST-OBS-004-001 / TEST-OBS-AUDITSEP (WP-OBS-004; FR-SEC-007, NFR-OBS-007) over REAL PostgreSQL.

Protected-action audit records live in the append-only ``audit`` schema of the
canonical PostgreSQL (``cap_approval_audit``, WP-HITL-005); telemetry is a
separate ``cap.log/v1`` stream with its own lifecycle (OpenObserve expiry, the
retention class ``telemetry``). Every approval decision is written to both, then
all telemetry is rotated and deleted: not one audit record or digest may be lost
(threshold = 0), and the audit rows refuse UPDATE/DELETE even from the database
owner that ran the migration.

Needs ``CAP_WP_OBS004_TEST_DATABASE_URL``: a disposable database whose name is
``cap_wp_obs004`` (CI creates it next to the WP-HITL-005 one). Missing input is a
failure, never a pass.
"""

from __future__ import annotations

import asyncio
import json
import logging
import logging.handlers
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import LiteralString, cast

import psycopg
import pytest
from cap_approval_audit import (
    ActorContext,
    ActorType,
    AppendResult,
    ApprovalDecision,
    ApprovalRecord,
    PostgresApprovalRecordStore,
    RevisionBindingSnapshot,
    SubjectReference,
    migrate_approval_database,
)
from cap_approval_audit.store import AsyncPostgresConnection
from cap_observability.standard import check_log_lines
from cap_observability.telemetry import JsonFormatter, resource_from_env

pytestmark = pytest.mark.integration

DATABASE = "cap_wp_obs004"
RECORDS = 40
PROPOSED = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
RESOURCE = resource_from_env(
    "hitl-approval",
    "0.1.0",
    {
        "CAP_ENVIRONMENT": "integration",
        "CAP_ENVIRONMENT_CLASS": "INTEGRATION",
        "CAP_RELEASE_ID": "0.1.0",
    },
)


def _dsn() -> str:
    dsn = os.environ.get("CAP_WP_OBS004_TEST_DATABASE_URL", "")
    if not dsn:
        pytest.fail("CAP_WP_OBS004_TEST_DATABASE_URL is required (UNKNOWN is not PASS)")
    with psycopg.connect(dsn) as connection:
        if connection.info.dbname != DATABASE:
            pytest.fail(f"refusing to use database {connection.info.dbname!r}")
    return dsn


def _record(index: int) -> ApprovalRecord:
    binding = RevisionBindingSnapshot.capture(
        {
            "action_proposal_id": f"proposal-{index}",
            "proposal_revision": "rev-1",
            "recovery_plan_id": f"plan-{index}",
            "content_digest": "sha256:" + f"{index:064x}",
            "world_id": "world-primary-1",
            "base_revision": "core-revision-1",
        }
    )
    return ApprovalRecord(
        approval_record_id=f"obs004-{index:03d}",
        approval_request_id=f"obs004-request-{index:03d}",
        action_class="IsolateMachine",
        subject=SubjectReference("Machine", "CNC-5AX-07"),
        proposal_ref=f"proposal-{index}",
        plan_ref=f"plan-{index}",
        plan_sha256=f"{index:064x}",
        decision=ApprovalDecision.APPROVED,
        decision_reason="Reviewed the bound recovery plan",
        actor=ActorContext("keycloak:approver-1", ActorType.HUMAN, "Quality", "L3"),
        policy_ref="authority-policy",
        policy_version="policy-1",
        policy_result="HUMAN_REQUIRED",
        revision_binding=binding,
        world_id="world-primary-1",
        environment_id="integration",
        proposed_at=PROPOSED,
        decided_at=PROPOSED + timedelta(seconds=index + 1),
    )


def _audit_rows(dsn: str) -> dict[str, str]:
    with psycopg.connect(dsn) as connection:
        rows = connection.execute(
            "SELECT approval_record_id, record_sha256 FROM audit.approval_records "
            "WHERE approval_record_id LIKE 'obs004-%'"
        ).fetchall()
    return {str(row[0]): str(row[1]) for row in rows}


def _telemetry(directory: Path) -> tuple[logging.Logger, logging.Handler]:
    handler = logging.handlers.RotatingFileHandler(
        directory / "hitl-approval.log", maxBytes=4096, backupCount=2
    )
    handler.setFormatter(JsonFormatter(RESOURCE))
    logger = logging.getLogger("wp-obs-004.audit-separation")
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    return logger, handler


def test_telemetry_rotation_and_deletion_lose_no_audit_record(tmp_path: Path) -> None:
    dsn = _dsn()
    migrate_approval_database(dsn)
    records = [_record(index) for index in range(RECORDS)]
    logger, handler = _telemetry(tmp_path)

    async def write() -> None:
        async with await psycopg.AsyncConnection.connect(dsn) as connection:
            store = PostgresApprovalRecordStore(
                cast(AsyncPostgresConnection, connection)
            )
            for item in records:
                result = await store.append(item)
                assert result in (AppendResult.INSERTED, AppendResult.ALREADY_RECORDED)
                await connection.commit()
                logger.info(
                    "approval decision recorded",
                    extra={
                        "event_name": "hitl.approval.recorded",
                        "attributes": {"approval_record_id": item.approval_record_id},
                    },
                )

    try:
        asyncio.run(write())
    finally:
        handler.close()
        logger.removeHandler(handler)

    logs = sorted(tmp_path.glob("hitl-approval.log*"))
    lines = [line for path in logs for line in path.read_text("utf-8").splitlines()]
    assert len(logs) > 1, "telemetry did not rotate"
    assert check_log_lines(lines) == []  # real cap.log/v1 telemetry
    before = _audit_rows(dsn)
    expected = {item.approval_record_id: item.sha256 for item in records}
    assert before == expected

    # Telemetry loss: every rotated and live file is removed (OpenObserve expiry
    # and container log rotation act only on telemetry stores).
    rotated = {json.loads(line)["timestamp"] for line in lines}
    for path in logs:
        path.unlink()
    assert not list(tmp_path.glob("hitl-approval.log*")) and rotated

    after = _audit_rows(dsn)
    lost = set(expected) - set(after)
    assert lost == set(), f"{len(lost)} audit records lost after telemetry deletion"
    assert after == expected  # no digest changed


MUTATIONS: dict[str, LiteralString] = {
    "update": "UPDATE audit.approval_records SET decision_reason = 'x' "
    "WHERE approval_record_id = 'obs004-000'",
    "delete": "DELETE FROM audit.approval_records "
    "WHERE approval_record_id = 'obs004-000'",
}


@pytest.mark.parametrize("mutation", sorted(MUTATIONS))
def test_audit_rows_refuse_mutation_even_by_the_owner(mutation: str) -> None:
    dsn = _dsn()
    migrate_approval_database(dsn)
    asyncio.run(_ensure_one())
    with psycopg.connect(dsn) as connection:
        with pytest.raises(psycopg.Error, match="append-only"):
            connection.execute(MUTATIONS[mutation])
        connection.rollback()
    assert "obs004-000" in _audit_rows(dsn)


async def _ensure_one() -> None:
    async with await psycopg.AsyncConnection.connect(
        os.environ["CAP_WP_OBS004_TEST_DATABASE_URL"]
    ) as connection:
        store = PostgresApprovalRecordStore(cast(AsyncPostgresConnection, connection))
        await store.append(_record(0))
        await connection.commit()
