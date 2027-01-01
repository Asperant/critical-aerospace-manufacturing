"""WP-AUTO-006 durable PostgreSQL persistence, least-privilege roles & v2 branch isolation."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, LiteralString, cast
from urllib.parse import quote

import psycopg
import pytest
from automation.history_producer import (
    PostgresApprovalAuditLookup,
    TemporalWorkflowHistoryProducer,
)
from automation.history_store import PostgresWorkflowHistoryStore, UpsertOutcome
from automation.migrate import migrate
from automation.model import ActionBinding, StateRevision
from automation.outcome import AutomationOutcome, OutcomeState
from automation.workflow_history import (
    AUTOMATION_AUDIENCE,
    WORKFLOW_HISTORY_READ_SCOPE,
    WORKFLOW_HISTORY_V2_CONTRACT,
    ApprovalAuditLink,
    WorkflowHistoryConflictError,
    WorkflowTimelineEntry,
    build_workflow_history_projection,
    create_workflow_history_app,
)
from automation.workflow_state import Observation, WorkflowStateRecord
from cap_approval_audit import migrate_approval_database  # type: ignore[import-untyped]
from cap_service_auth import ServicePrincipal  # type: ignore[import-untyped]
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import DictRow, dict_row

pytestmark = pytest.mark.integration

# The pinned Temporal test server and workflow doubles live with the automation
# tests. The server is a test double for the engine, not DEP-095 evidence.
sys.path.insert(
    0, str(Path(__file__).resolve().parents[2] / "services/automation/tests")
)
engine = importlib.import_module("temporal_server").engine


def _dsn_with_user(base_dsn: str, user: str, password: str, dbname: str) -> str:
    parsed = conninfo_to_dict(base_dsn)
    return make_conninfo(
        host=str(parsed.get("host", "127.0.0.1")),
        port=str(parsed.get("port", "5432")),
        dbname=dbname,
        user=user,
        password=password,
    )


class _StubVerifier:
    def __init__(self, principals: dict[str, ServicePrincipal]) -> None:
        self._principals = principals

    def verify(self, token: str) -> ServicePrincipal:
        return self._principals[token]


def _assert_producer_persists_exact_approval_link(
    engine: Any, *, seed_dsn: str, audit_dsn: str, writer_dsn: str, reader_dsn: str
) -> None:
    flows = importlib.import_module("test_temporal_workflow")
    flow = flows.live()
    binding: ActionBinding = flow.case.binding
    # No branch on the workflow context: the branch can then only come from the
    # approval request row joined to the record.
    assert flows.request_for(flow).context.branch_id is None
    decided_at = datetime.now(UTC)
    binding_hex = "e" * 64

    with psycopg.connect(seed_dsn) as seed_conn:
        seed_conn.execute(
            """
            INSERT INTO audit.approval_requests (
                approval_request_id, requester_id, actor_assertion_jti,
                idempotency_key, binding_json, presentation_json,
                binding_sha256, request_sha256, created_at, expires_at
            ) VALUES (
                'apr-producer-1', 'cap-automation', 'jti-producer-1',
                'idem-producer-1', %s::jsonb, '{}'::jsonb, %s, %s, %s, %s
            )
            """,
            (
                json.dumps(
                    {
                        "world_id": binding.world_id,
                        "branch_id": "branch-producer-1",
                        "action_proposal_id": binding.proposal_id,
                    }
                ),
                binding_hex,
                "f" * 64,
                decided_at,
                decided_at + timedelta(hours=1),
            ),
        )
        seed_conn.execute(
            """
            INSERT INTO audit.approval_records (
                approval_record_id, schema_version, approval_request_id,
                action_class, subject_kind, subject_id, actor_id, actor_type,
                actor_role, authority_level, decision, decision_reason,
                policy_ref, policy_version, policy_result, proposal_ref,
                command_ref, command_version, command_sha256, action_outcome,
                world_id, environment_id, revision_binding_sha256,
                proposed_at, recorded_at, executed_at, record_json, record_sha256
            ) VALUES (
                'rec-producer-1', 'approval-record.v1', 'apr-producer-1',
                %s, %s, %s, 'op-producer', 'HUMAN',
                'MANUFACTURING_OPERATIONS', 'L3', 'APPROVED', 'exact binding',
                'pol-1', '1', 'ALLOW', %s,
                'cmd-producer-1', %s, %s, 'COMMAND_ISSUED',
                %s, %s, %s,
                %s, %s, %s, %s::jsonb, %s
            )
            """,
            (
                binding.command_type,
                binding.target_type,
                binding.target_id,
                binding.proposal_id,
                str(binding.command_version),
                binding.command_digest.removeprefix("sha256:"),
                binding.world_id,
                binding.environment_id,
                binding_hex,
                decided_at,
                decided_at,
                decided_at,
                json.dumps({"approval_revision": 4}),
                hashlib.sha256(b"rec-producer-1").hexdigest(),
            ),
        )

    async def exercise() -> tuple[str, str]:
        run = flows.Run(engine, flow)
        async with run.worker():
            await run.start()
            await run.reached(flows.WAITING)
            await run.handle.signal(
                flows.ProtectedActionWorkflow.decision_recorded, "req-1"
            )
            await run.handle.result()
            producer = TemporalWorkflowHistoryProducer(
                client=run.client,
                store=PostgresWorkflowHistoryStore(writer_dsn),
                approval_lookup=PostgresApprovalAuditLookup(audit_dsn),
                clock=flows.now,
            )
            workflow_id, run_id = run.handle.id, run.handle.result_run_id
            status, _ = await producer.sync_workflow_run(workflow_id, run_id=run_id)
            assert status is UpsertOutcome.INSERTED
            return workflow_id, run_id

    workflow_id, run_id = engine.run(exercise())

    persisted = PostgresWorkflowHistoryStore(reader_dsn).get(workflow_id, run_id)
    assert persisted is not None
    assert persisted.branch_id == "branch-producer-1"
    assert persisted.branch_binding_source == "APPROVAL_REQUEST_BINDING"
    assert persisted.approval_link == ApprovalAuditLink(
        approval_request_id="apr-producer-1",
        approval_revision=4,
        decision="APPROVED",
        decided_by="op-producer",
        decided_at=decided_at,
        binding_digest="sha256:" + binding_hex,
        approval_record_ref="rec-producer-1",
        world_id=binding.world_id,
        action_id=binding.action_id,
    )


def test_automation_workflow_history_postgres_persistence_and_isolation(
    engine: Any,
) -> None:
    admin_dsn = os.environ.get("CI_PG_DSN")
    if not admin_dsn:
        pytest.fail(
            "CI_PG_DSN is required; start services with ci/scripts/integration_services.sh up"
        )

    suffix = uuid.uuid4().hex[:8]
    db_name = f"cap_auto006_{suffix}"
    migrator = f"cap_auto_mig_{suffix}"
    writer = f"cap_auto_wrt_{suffix}"
    reader = f"cap_auto_rdr_{suffix}"
    audit_reader = f"cap_auto_aud_{suffix}"
    pw = f"pw_{suffix}_{quote('safe')}"

    with psycopg.connect(admin_dsn, autocommit=True) as admin_conn:
        for role in (migrator, writer, reader, audit_reader):
            admin_conn.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(pw)
                )
            )
        admin_conn.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(db_name), sql.Identifier(migrator)
            )
        )

    try:
        mig_dsn = _dsn_with_user(admin_dsn, migrator, pw, db_name)
        wrt_dsn = _dsn_with_user(admin_dsn, writer, pw, db_name)
        rdr_dsn = _dsn_with_user(admin_dsn, reader, pw, db_name)
        aud_dsn = _dsn_with_user(admin_dsn, audit_reader, pw, db_name)

        with psycopg.Connection[DictRow].connect(
            mig_dsn, row_factory=dict_row
        ) as mig_conn:
            with mig_conn.transaction():
                mig_conn.execute("CREATE SCHEMA automation")
                applied = migrate(mig_conn, writer, reader_role=reader)
                assert applied is True
            with mig_conn.transaction():
                assert migrate(mig_conn, writer, reader_role=reader) is False

        forbidden_reader: tuple[LiteralString, ...] = (
            "INSERT INTO automation.workflow_history_projection (workflow_id) VALUES ('x')",
            "DELETE FROM automation.workflow_history_projection",
            "CREATE TABLE automation.forbidden (id int)",
        )
        with psycopg.connect(rdr_dsn) as rdr_conn:
            for stmt in forbidden_reader:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    rdr_conn.execute(stmt)
                rdr_conn.rollback()

        forbidden_writer: tuple[LiteralString, ...] = (
            "DELETE FROM automation.workflow_history_projection",
            "TRUNCATE automation.workflow_history_projection",
        )
        with psycopg.connect(wrt_dsn) as wrt_conn:
            for stmt in forbidden_writer:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    wrt_conn.execute(stmt)
                wrt_conn.rollback()

        # Public production migration API: applies the packaged audit schema and
        # grants USAGE + SELECT only to the dedicated audit reader; the projection
        # writer and reader get nothing.
        migrate_approval_database(mig_dsn, reader_roles=(audit_reader,))

        audit_selects: tuple[LiteralString, ...] = (
            "SELECT 1 FROM audit.approval_records LIMIT 1",
            "SELECT 1 FROM audit.approval_requests LIMIT 1",
            "SELECT 1 FROM audit.approval_consumptions LIMIT 1",
        )
        for projection_dsn in (wrt_dsn, rdr_dsn):
            with psycopg.connect(projection_dsn) as denied_conn:
                for stmt in audit_selects:
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        denied_conn.execute(stmt)
                    denied_conn.rollback()

        t0 = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
        d_plan = "sha256:" + "a" * 64
        d_cmd = "sha256:" + "b" * 64
        binding_hex = "c" * 64
        req_id = "apr-pg-101"
        rec_id = "rec-pg-101"
        with psycopg.connect(mig_dsn) as seed_conn:
            seed_conn.execute(
                """
                INSERT INTO audit.approval_requests (
                    approval_request_id, requester_id, actor_assertion_jti,
                    idempotency_key, binding_json, presentation_json,
                    binding_sha256, request_sha256, created_at, expires_at
                ) VALUES (
                    %s, 'cap-automation', 'jti-1', 'idem-apr-1',
                    %s::jsonb, '{}'::jsonb, %s, %s, %s, %s
                )
                """,
                (
                    req_id,
                    json.dumps(
                        {
                            "world_id": "DEMO-WORLD",
                            "run_id": "simrun-101",
                            "branch_id": "branch-primary-1",
                            "action_proposal_id": "prop-101",
                        }
                    ),
                    binding_hex,
                    "d" * 64,
                    t0,
                    t0 + timedelta(hours=1),
                ),
            )
            seed_conn.execute(
                """
                INSERT INTO audit.approval_records (
                    approval_record_id, schema_version, approval_request_id,
                    action_class, subject_kind, subject_id, actor_id, actor_type,
                    actor_role, authority_level, decision, decision_reason,
                    policy_ref, policy_version, policy_result, proposal_ref,
                    plan_ref, plan_sha256, command_ref, command_version, command_sha256,
                    action_outcome, world_id, environment_id, revision_binding_sha256,
                    proposed_at, recorded_at, executed_at, record_json, record_sha256
                ) VALUES (
                    %s, 'approval-record.v1', %s,
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s::jsonb, %s
                )
                """,
                (
                    rec_id,
                    req_id,
                    "DispatchLot",
                    "Lot",
                    "LOT-7",
                    "op-supervisor",
                    "HUMAN",
                    "MANUFACTURING_OPERATIONS",
                    "L3",
                    "APPROVED",
                    "verified recovery plan",
                    "pol-1",
                    "1",
                    "ALLOW",
                    "prop-101",
                    "plan-101",
                    "a" * 64,
                    "cmd-101",
                    "1",
                    "b" * 64,
                    "COMMAND_ISSUED",
                    "DEMO-WORLD",
                    "DEMO",
                    binding_hex,
                    t0,
                    t0 + timedelta(seconds=5),
                    t0 + timedelta(seconds=6),
                    json.dumps({"approval_revision": 2}),
                    hashlib.sha256(b"rec-pg-101").hexdigest(),
                ),
            )
            seed_conn.commit()

        binding = ActionBinding(
            action_id="act-pg-101",
            world_id="DEMO-WORLD",
            environment_id="DEMO",
            proposal_id="prop-101",
            proposal_revision="prop-r1",
            plan_id="plan-101",
            plan_digest=d_plan,
            plan_producer_id="scheduler-service",
            command_type="DispatchLot",
            command_version=1,
            target_type="Lot",
            target_id="LOT-7",
            command_digest=d_cmd,
            state_basis=(
                StateRevision(entity_type="Lot", entity_id="LOT-7", revision="lot-r9"),
            ),
        )
        # The projection writer identity must not be able to read approval audit.
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            PostgresApprovalAuditLookup(wrt_dsn).lookup(binding)

        link, req_branch = PostgresApprovalAuditLookup(aud_dsn).lookup(binding)
        assert link is not None and link.approval_revision == 2
        assert req_branch == "branch-primary-1"

        forbidden_audit_reader: tuple[LiteralString, ...] = (
            "INSERT INTO audit.approval_requests (approval_request_id) VALUES ('x')",
            "UPDATE audit.approval_records SET decision = 'REJECTED'",
            "DELETE FROM audit.approval_requests",
            "TRUNCATE audit.approval_records",
            "CREATE TABLE audit.forbidden (id int)",
            "SELECT 1 FROM automation.workflow_history_projection LIMIT 1",
        )
        with psycopg.connect(aud_dsn) as aud_conn:
            for stmt in forbidden_audit_reader:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    aud_conn.execute(stmt)
                aud_conn.rollback()

        outcome = AutomationOutcome(
            state=OutcomeState.VERIFIED_SUCCESS,
            reasons=(),
            action_id="act-pg-101",
            world_id="DEMO-WORLD",
            command_id="cmd-101",
            idempotency_key="idem-101",
            command_digest=d_cmd,
            core_outcome="ACCEPTED",
            core_event_id="evt-101",
            twin_status="VERIFIED",
            attempts=1,
        )
        state_rec = WorkflowStateRecord(
            observation=Observation.TERMINAL,
            engine_status="COMPLETED",
            observed_at=t0 + timedelta(seconds=10),
            workflow_id="wf-pg-101",
            run_id="run-pg-101",
            definition_id="SINGLE_PROTECTED_ACTION",
            definition_version=1,
            environment_id="DEMO",
            world_id="DEMO-WORLD",
            action_id="act-pg-101",
            correlation_id="corr-pg-101",
            simulation_run_id="simrun-101",
            lifecycle=("CREATED:", "RUNNING:", "COMPLETED:"),
            outcome=outcome,
            branch_id=req_branch,
        )
        timeline = (
            WorkflowTimelineEntry(
                1, t0, "CREATED", None, "TEMPORAL_WORKFLOW", "created"
            ),
            WorkflowTimelineEntry(
                2,
                t0 + timedelta(seconds=5),
                "RUNNING",
                None,
                "TEMPORAL_WORKFLOW",
                "running",
            ),
            WorkflowTimelineEntry(
                3,
                t0 + timedelta(seconds=10),
                "COMPLETED",
                None,
                "TEMPORAL_WORKFLOW",
                "done",
            ),
        )
        proj = build_workflow_history_projection(
            binding=binding,
            state_record=state_rec,
            recorded_at=t0 + timedelta(seconds=10),
            timeline=timeline,
            approval_link=link,
            branch_id=req_branch,
            branch_binding_source="APPROVAL_REQUEST_BINDING",
        )

        writer_store = PostgresWorkflowHistoryStore(wrt_dsn)
        st1, saved1 = writer_store.upsert_history(proj)
        assert st1 is UpsertOutcome.INSERTED
        st2, _ = writer_store.upsert_history(proj)
        assert st2 is UpsertOutcome.DUPLICATE_NOOP

        conflicting = build_workflow_history_projection(
            binding=binding,
            state_record=state_rec,
            recorded_at=t0 + timedelta(seconds=15),
            timeline=timeline,
            approval_link=link,
            branch_id=req_branch,
            branch_binding_source="APPROVAL_REQUEST_BINDING",
        )
        with pytest.raises(WorkflowHistoryConflictError):
            writer_store.upsert_history(conflicting)

        reader_store = PostgresWorkflowHistoryStore(rdr_dsn)
        reader_store.check_health()
        verifier = _StubVerifier(
            {
                "tok-bff": ServicePrincipal(
                    client_id="cap-operations-bff",
                    audience=AUTOMATION_AUDIENCE,
                    scopes=frozenset({WORKFLOW_HISTORY_READ_SCOPE}),
                    subject="bff",
                    expires_at=t0 + timedelta(hours=1),
                )
            }
        )
        client: Any = TestClient(
            create_workflow_history_app(
                reader_store, verifier, health_check=reader_store.check_health
            )
        )
        assert client.get("/healthz").status_code == 200
        v2: Any = client.get(
            "/internal/v2/workflows/history?world_id=DEMO-WORLD&branch_id=branch-primary-1",
            headers={"Authorization": "Bearer tok-bff"},
        )
        assert v2.status_code == 200
        v2_body = cast(dict[str, Any], v2.json())
        assert v2_body["contract_version"] == WORKFLOW_HISTORY_V2_CONTRACT
        assert v2_body["items"][0]["content_digest"] == saved1.v2_content_digest
        assert (
            client.get(
                "/internal/v2/workflows/wf-pg-101/runs/run-pg-101/history"
                "?world_id=DEMO-WORLD&branch_id=wrong-branch",
                headers={"Authorization": "Bearer tok-bff"},
            ).status_code
            == 409
        )

        _assert_producer_persists_exact_approval_link(
            engine,
            seed_dsn=mig_dsn,
            audit_dsn=aud_dsn,
            writer_dsn=wrt_dsn,
            reader_dsn=rdr_dsn,
        )
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as admin_conn:
            admin_conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
                (db_name,),
            )
            admin_conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name))
            )
            for role in (audit_reader, reader, writer, migrator):
                admin_conn.execute(
                    sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role))
                )
