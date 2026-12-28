"""WP-HITL-007 break-glass drill on real PostgreSQL 18 (TEST-SEC-BREAKGLASS, TEST-SEC-AUDIT).

A disposable database receives the packaged approval-audit migrations. The drill
then exercises the break-glass path end to end and counts, for NFR-SEC-012, how
many authorized invocations produced their explicit high-risk audit record. Every
refused attempt must leave no row, direct SQL must not be able to widen what a
grant allows, and every use stays pending until its human post-action review.
A ``cap.break-glass-drill/v1`` report goes to ``$CAP_SCENARIO_REPORT_DIR``.
"""

# pyright: reportMissingImports=false, reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, LiteralString, cast

import psycopg
import pytest
from cap_approval_audit import migrate_approval_database
from cap_approval_audit.break_glass import (
    BreakGlassConnection,
    BreakGlassError,
    BreakGlassGrant,
    BreakGlassReason,
    BreakGlassReview,
    BreakGlassUse,
    PostgresBreakGlassStore,
)
from cap_approval_audit.records import ActorContext, ActorType, SubjectReference
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
T0 = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
WINDOW = timedelta(minutes=30)
HUMAN = ActorContext("operator-7", ActorType.HUMAN, "SHIFT_SUPERVISOR", "L4")
OTHER_HUMAN = ActorContext("operator-8", ActorType.HUMAN, "SHIFT_SUPERVISOR", "L4")
REVIEWER = ActorContext("qa-lead-2", ActorType.HUMAN, "QUALITY_LEAD", "L3")
TARGET = SubjectReference("Lot", "LOT-BG-1")
USES = 3


def _grant(**changes: Any) -> BreakGlassGrant:
    values: dict[str, Any] = {
        "grant_id": "bg-drill-1",
        "actor": HUMAN,
        "reason": "approval service unavailable while a Level 3 hold release is pending",
        "incident_ref": "INC-DRILL-1",
        "action_class": "EXCEPTIONAL_GOVERNANCE_OVERRIDE",
        "action_id": "ReleaseMaterialHold",
        "target": TARGET,
        "world_id": "WORLD-DRILL",
        "environment_id": "INTEGRATION",
        "overrides": frozenset({"APPROVAL_QUORUM"}),
        "policy_ref": "authority-policy.v1",
        "policy_version": "1",
        "policy_decision": "BREAK_GLASS_ONLY",
        "granted_at": T0,
        "expires_at": T0 + WINDOW,
    }
    values.update(changes)
    return BreakGlassGrant(**values)


def _use(index: int, **changes: Any) -> BreakGlassUse:
    values: dict[str, Any] = {
        "use_id": f"bg-use-{index}",
        "grant_id": "bg-drill-1",
        "actor_id": HUMAN.principal_id,
        "action_id": "ReleaseMaterialHold",
        "target": TARGET,
        "world_id": "WORLD-DRILL",
        "command_ref": f"cmd-bg-{index}",
        "command_schema": "ReleaseMaterialHold.v1",
        "used_at": T0 + timedelta(minutes=5 + index),
    }
    values.update(changes)
    return BreakGlassUse(**values)


def _review(index: int, **changes: Any) -> BreakGlassReview:
    values: dict[str, Any] = {
        "review_id": f"bg-review-{index}",
        "use_id": f"bg-use-{index}",
        "reviewer": REVIEWER,
        "why_needed": "pending hold release blocked a due shipment",
        "why_normal_path_failed": "approval service outage (drill)",
        "what_applied": f"ReleaseMaterialHold via cmd-bg-{index}",
        "impact": "lot released without normal quorum (drill)",
        "corrective_action_required": False,
        "corrective_action": None,
        "reviewed_at": T0 + timedelta(hours=2),
    }
    values.update(changes)
    return BreakGlassReview(**values)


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


@pytest.fixture
def drill_dsn() -> Any:
    admin = os.environ.get("CI_PG_DSN")
    if not admin:
        pytest.fail(
            "CI_PG_DSN is required; start services with ci/scripts/integration_services.sh up"
        )
    name = f"cap_break_glass_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    params = conninfo_to_dict(admin)
    params["dbname"] = name
    try:
        yield make_conninfo("", **params)
    finally:
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(name)
                )
            )


def test_break_glass_drill(drill_dsn: str) -> None:
    applied = migrate_approval_database(drill_dsn)
    assert "0004_break_glass.sql" in applied
    asyncio.run(_drill(drill_dsn))


async def _count(connection: Any, table: str) -> int:
    cursor = await connection.execute(
        sql.SQL("SELECT count(*) FROM audit.{}").format(sql.Identifier(table))
    )
    row = await cursor.fetchone()
    return int(row[0])


async def _drill(dsn: str) -> None:
    refused: dict[str, str] = {}
    database_refused: dict[str, str] = {}
    async with await psycopg.AsyncConnection.connect(
        dsn, autocommit=True
    ) as connection:
        store = PostgresBreakGlassStore(
            cast(BreakGlassConnection, connection), max_duration=WINDOW
        )

        async def refuse(name: str, attempt: Callable[[], Awaitable[object]]) -> None:
            before = (
                await _count(connection, "break_glass_uses"),
                await _count(connection, "break_glass_grants"),
            )
            try:
                async with connection.transaction():
                    await attempt()
            except BreakGlassError as error:
                refused[name] = error.reason.value
            else:
                refused[name] = "ACCEPTED"
            after = (
                await _count(connection, "break_glass_uses"),
                await _count(connection, "break_glass_grants"),
            )
            assert after == before, f"{name} left rows behind"

        async def refuse_sql(
            name: str, statement: LiteralString, params: tuple[object, ...]
        ) -> None:
            try:
                async with connection.transaction():
                    await connection.execute(statement, params)
            except psycopg.Error as error:
                database_refused[name] = type(error).__name__
            else:
                database_refused[name] = "ACCEPTED"

        # Grants that must never be opened.
        def invalid(**changes: Any) -> Callable[[], Awaitable[object]]:
            async def attempt() -> object:
                return await store.record_grant(
                    _grant(grant_id=f"bg-bad-{len(refused)}", **changes)
                )

            return attempt

        await refuse(
            "ai_actor",
            invalid(
                actor=ActorContext(
                    "ai-intelligence", ActorType.SERVICE, "AI_AGENT", "L4"
                )
            ),
        )
        await refuse("denied_is_not_eligible", invalid(policy_decision="DENIED"))
        await refuse(
            "direct_db_mutation_class", invalid(action_class="DIRECT_DATABASE_MUTATION")
        )
        await refuse(
            "hard_limit_override",
            invalid(overrides=frozenset({"CORE_DOMAIN_INVARIANTS"})),
        )
        await refuse(
            "window_above_ceiling",
            invalid(expires_at=T0 + WINDOW + timedelta(seconds=1)),
        )

        async with connection.transaction():
            digest = await store.record_grant(_grant())
            assert await store.record_grant(_grant()) == digest  # idempotent retry

        # Uses outside the grant.
        def bad_use(**changes: Any) -> Callable[[], Awaitable[object]]:
            async def attempt() -> object:
                return await store.authorize_use(_use(99, **changes))

            return attempt

        await refuse("other_actor", bad_use(actor_id=OTHER_HUMAN.principal_id))
        await refuse(
            "other_target", bad_use(target=SubjectReference("Lot", "LOT-OTHER"))
        )
        await refuse("other_world", bad_use(world_id="WORLD-OTHER"))
        await refuse("other_action", bad_use(action_id="ScrapComponent"))
        await refuse("expired", bad_use(used_at=T0 + WINDOW))
        await refuse("before_grant", bad_use(used_at=T0 - timedelta(seconds=1)))
        await refuse("unknown_grant", bad_use(grant_id="bg-missing"))

        # Authorized invocations: each must leave exactly one BREAK_GLASS_USED record.
        for index in range(USES):
            async with connection.transaction():
                await store.authorize_use(_use(index))
        async with connection.transaction():
            await store.authorize_use(_use(0))  # identical retry is not a second record
        await refuse(
            "use_id_reused",
            lambda: store.authorize_use(_use(0, command_ref="cmd-other")),
        )

        rows = await (
            await connection.execute(
                "SELECT use_id, event_type, severity, record_json FROM audit.break_glass_uses ORDER BY use_id"
            )
        ).fetchall()
        mandatory = (
            "actor",
            "reason",
            "incident_ref",
            "action_id",
            "target",
            "scope",
            "used_at",
        )
        complete = [
            row
            for row in rows
            if row[1] == "BREAK_GLASS_USED"
            and row[2] == "HIGH"
            and all(row[3].get(key) for key in mandatory)
            and row[3]["actor"]["actor_type"] == "HUMAN"
        ]

        # Direct SQL cannot widen a grant or rewrite the audit trail.
        use_insert = (
            "INSERT INTO audit.break_glass_uses (use_id, grant_id, actor_id, action_id, target_kind, "
            "target_id, world_id, event_type, severity, command_ref, command_schema, used_at, "
            "record_json, record_sha256) VALUES (%s, 'bg-drill-1', %s, 'ReleaseMaterialHold', 'Lot', "
            "'LOT-BG-1', 'WORLD-DRILL', 'BREAK_GLASS_USED', 'HIGH', 'cmd-x', 'X.v1', %s, '{}', %s)"
        )
        await refuse_sql(
            "sql_other_actor",
            use_insert,
            ("sql-1", "operator-8", T0 + timedelta(minutes=1), "0" * 64),
        )
        await refuse_sql(
            "sql_out_of_window",
            use_insert,
            ("sql-2", "operator-7", T0 + WINDOW, "0" * 64),
        )
        await refuse_sql(
            "sql_update_use",
            "UPDATE audit.break_glass_uses SET severity = 'LOW' WHERE use_id = %s",
            ("bg-use-0",),
        )
        await refuse_sql(
            "sql_delete_use",
            "DELETE FROM audit.break_glass_uses WHERE use_id = %s",
            ("bg-use-1",),
        )
        await refuse_sql(
            "sql_update_grant",
            "UPDATE audit.break_glass_grants SET expires_at = expires_at + interval '1 day' WHERE grant_id = %s",
            ("bg-drill-1",),
        )
        await refuse_sql(
            "sql_widen_overrides",
            "INSERT INTO audit.break_glass_grants (grant_id, actor_id, actor_type, actor_role, authority_level, reason, "
            "incident_ref, action_class, action_id, target_kind, target_id, world_id, environment_id, overrides, policy_ref, "
            "policy_version, policy_decision, granted_at, expires_at, record_json, record_sha256) VALUES "
            "('sql-g', 'x', 'HUMAN', 'r', 'L4', 'r', 'i', 'EXCEPTIONAL_GOVERNANCE_OVERRIDE', 'a', 'Lot', 't', 'w', 'e', "
            "ARRAY['CORE_DOMAIN_INVARIANTS'], 'p', '1', 'BREAK_GLASS_ONLY', %s, %s, '{}', %s)",
            (T0, T0 + WINDOW, "0" * 64),
        )

        # Mandatory post-action review.
        pending_before = await store.pending_reviews()
        await refuse(
            "review_before_use", lambda: store.record_review(_review(0, reviewed_at=T0))
        )
        await refuse(
            "review_unknown_use",
            lambda: store.record_review(_review(7, use_id="bg-use-missing")),
        )
        for index in range(USES):
            async with connection.transaction():
                await store.record_review(
                    _review(index)
                    if index
                    else replace(
                        _review(0),
                        corrective_action_required=True,
                        corrective_action="restore approval HA",
                    )
                )
        pending_after = await store.pending_reviews()
        audit_rows = len(rows)

    expected_refusals = {
        "ai_actor": BreakGlassReason.HUMAN_ACTOR_REQUIRED.value,
        "denied_is_not_eligible": BreakGlassReason.NOT_BREAK_GLASS_ELIGIBLE.value,
        "direct_db_mutation_class": BreakGlassReason.ACTION_NEVER_BREAK_GLASS.value,
        "hard_limit_override": BreakGlassReason.HARD_LIMIT_NOT_OVERRIDABLE.value,
        "window_above_ceiling": BreakGlassReason.WINDOW_TOO_LONG.value,
        "other_actor": BreakGlassReason.ACTOR_MISMATCH.value,
        "other_target": BreakGlassReason.TARGET_MISMATCH.value,
        "other_world": BreakGlassReason.WORLD_MISMATCH.value,
        "other_action": BreakGlassReason.ACTION_MISMATCH.value,
        "expired": BreakGlassReason.GRANT_NOT_ACTIVE.value,
        "before_grant": BreakGlassReason.GRANT_NOT_ACTIVE.value,
        "unknown_grant": BreakGlassReason.GRANT_NOT_FOUND.value,
        "use_id_reused": BreakGlassReason.USE_CONFLICT.value,
        "review_before_use": BreakGlassReason.REVIEW_BEFORE_USE.value,
        "review_unknown_use": BreakGlassReason.USE_NOT_FOUND.value,
    }
    checks = {
        "every_invocation_has_one_high_risk_record": audit_rows == USES
        and len(complete) == USES,
        "refusals_have_exact_reasons": refused == expected_refusals,
        "database_rejects_widening_or_rewrite": bool(database_refused)
        and all(outcome != "ACCEPTED" for outcome in database_refused.values()),
        "uses_pending_until_reviewed": pending_before
        == tuple(f"bg-use-{i}" for i in range(USES)),
        "no_use_left_unreviewed": pending_after == (),
    }
    report = {
        "schema": "cap.break-glass-drill/v1",
        "verification": ["TEST-SEC-BREAKGLASS", "TEST-SEC-AUDIT"],
        "requirements": ["FR-HITL-010", "NFR-SEC-012"],
        "environment_class": os.environ.get("CAP_ENVIRONMENT_CLASS") or "CI",
        "source_revision": _revision(),
        "counters": {
            "authorized_invocations": USES,
            "high_risk_audit_records": len(complete),
            "audit_coverage_percent": round(100.0 * len(complete) / USES, 1),
            "refused_attempts": len(refused),
            "rows_from_refused_attempts": 0,
            "database_refusals": database_refused,
            "pending_reviews_before": len(pending_before),
            "pending_reviews_after": len(pending_after),
        },
        "refusals": refused,
        "checks": checks,
        "result": "PASS" if all(checks.values()) else "FAIL",
        "generated_at": datetime.now(UTC).isoformat(),
    }
    target = os.environ.get("CAP_SCENARIO_REPORT_DIR")
    if target:
        path = Path(target) / "BREAK-GLASS-DRILL.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    assert report["result"] == "PASS", json.dumps(report, indent=2)
