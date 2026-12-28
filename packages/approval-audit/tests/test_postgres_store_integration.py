from __future__ import annotations

import asyncio
import os
from dataclasses import replace
from datetime import timedelta
from importlib import import_module
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from cap_approval_audit import (
    ActionOutcome,
    AppendResult,
    ApprovalRecordConflict,
    ApprovalVerificationRequest,
    PostgresApprovalRecordStore,
    PostgresApprovalVerifier,
    RevisionBindingSnapshot,
)
from cap_approval_audit.store import AsyncPostgresConnection
from test_records import record


@pytest.mark.integration
def test_postgres_migration_and_append_only_store() -> None:
    dsn = os.environ.get("CAP_WP_HITL005_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires a disposable WP-HITL-005 PostgreSQL test database")

    psycopg = import_module("psycopg")
    async_connection = psycopg.AsyncConnection

    migrations = Path(__file__).parents[1] / "src" / "cap_approval_audit" / "migrations"
    migration_sql = [
        (migrations / "0001_approval_records.sql").read_text(encoding="utf-8"),
        (migrations / "0002_approval_consumptions.sql").read_text(encoding="utf-8"),
        (migrations / "0003_approval_requests_and_decision_idempotency.sql").read_text(
            encoding="utf-8"
        ),
    ]
    approval_id = str(uuid4())
    item = record(approval_record_id=approval_id)

    async def exercise() -> None:
        async with await async_connection.connect(dsn) as connection:
            if connection.info.dbname != "cap_wp_hitl005":
                raise AssertionError(
                    "integration test must use cap_wp_hitl005 database"
                )
            for migration in migration_sql:
                await connection.execute(migration)
            await connection.commit()

            store = PostgresApprovalRecordStore(
                cast(AsyncPostgresConnection, connection)
            )
            assert await store.append(item) is AppendResult.INSERTED
            await connection.commit()

            request_binding = {
                "action_type": "ExecuteApprovedReworkDirective.v1",
                "directive_id": "directive-1",
                "directive_revision": "directive-r3",
                "action_proposal_id": "proposal-41",
                "proposal_revision": "proposal-r8",
                "recovery_plan_id": "plan-12",
                "recovery_plan_content_digest": "sha256:" + "b" * 64,
                "schedule_candidate_id": "candidate-2",
                "target": "lot-3",
                "decision_context_version": "context-r1",
                "base_revision": "core-r22",
                "expected_revision": "core-r22",
                "target_revision": "lot-r7",
                "world_id": "world-primary-1",
                "run_id": "simrun-3",
                "branch_id": "PRIMARY",
                "authority": {
                    "risk_class": "R2",
                    "policy_id": "authority-policy",
                    "policy_version": "policy-4",
                    "action_id": "ExecuteApprovedReworkDirective",
                    "action_version": 1,
                    "variant": "REWORK_EXECUTION",
                    "authority_level": "L3",
                    "decision": "HUMAN_REQUIRED",
                    "reason_code": "HITL_REQUIRED",
                    "hard_human_required": True,
                    "dual_approval_required": False,
                    "required_approver_roles": ["Quality"],
                    "required_approval_count": 1,
                },
                "target_scope": {
                    "target_id": "lot-3",
                    "lot_id": "lot-3",
                    "component_id": "component-9",
                },
                "policy_version": "policy-4",
                "expires_at": "2027-01-01T00:00:00+00:00",
                "idempotency_key": "rework-1",
                "route_visit_id": "visit-2",
                "operation_id": "op-rework-1",
                "requested_by": "keycloak:requester",
            }
            approval_request_id = str(uuid4())
            bound_item = replace(
                item,
                approval_record_id=str(uuid4()),
                approval_request_id=approval_request_id,
                action_class="ExecuteApprovedReworkDirective.v1",
                proposal_ref="proposal-41",
                revision_binding=RevisionBindingSnapshot.capture(request_binding),
                policy_result="HUMAN_REQUIRED",
                world_id="world-primary-1",
            )
            assert await store.append(bound_item) is AppendResult.INSERTED
            await connection.commit()
            verifier = PostgresApprovalVerifier(connection)
            approval_request = ApprovalVerificationRequest(
                approval_request_id, request_binding, "core-service"
            )
            result = await verifier.verify(approval_request)
            assert result.approval_record_ids == (bound_item.approval_record_id,)
            consumed = await verifier.consume(approval_request)
            await connection.commit()
            assert consumed.approval_request_id == approval_request_id
            retried = await verifier.consume(approval_request)
            assert retried == consumed
            await connection.commit()
            assert await store.append(item) is AppendResult.ALREADY_RECORDED
            await connection.commit()

            verified = replace(
                item,
                approval_record_id=str(uuid4()),
                action_outcome=ActionOutcome.EFFECT_VERIFIED,
                command_ref="command-2",
                command_version="command.v1",
                command_sha256="c" * 64,
                executed_at=item.decided_at.replace(microsecond=0)
                + timedelta(seconds=1),
                effect_ref="core-effect-5",
                effect_at=item.decided_at.replace(microsecond=0) + timedelta(seconds=2),
                verification_ref="effect-verification-1",
                verified_at=item.decided_at.replace(microsecond=0)
                + timedelta(seconds=3),
            )
            assert await store.append(verified) is AppendResult.INSERTED
            await connection.commit()

            changed = replace(item, decision_reason="changed immutable payload")
            with pytest.raises(ApprovalRecordConflict):
                await store.append(changed)
            await connection.rollback()

            try:
                await connection.execute(
                    "UPDATE audit.approval_records SET decision_reason = %s "
                    "WHERE approval_record_id = %s",
                    ("mutated", approval_id),
                )
            except Exception as exc:
                if exc.__class__.__name__ != "RaiseException":
                    raise
                await connection.rollback()
            else:
                raise AssertionError("audit update unexpectedly succeeded")

            cursor = await connection.execute(
                "SELECT record_sha256 FROM audit.approval_records "
                "WHERE approval_record_id = %s",
                (approval_id,),
            )
            row = await cursor.fetchone()
            assert row is not None and row[0] == item.sha256

    asyncio.run(exercise())
