"""Real PostgreSQL 18 two-phase schedule activation TX, drift, replay, and crash recovery tests."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import psycopg
import pytest
from cap_authority_policy import AuthorityPolicy
from cap_demo_runtime.hitl_enforcement import (
    HitlRejectedError,
    canonical_binding_sha256,
)
from cap_demo_runtime.schedule_activation_facts import HttpScheduleActivationFactsPort
from cap_demo_runtime.schedule_activation_tx import (
    build_schedule_activation_consume_binding,
    execute_two_phase_schedule_activation,
    reconcile_stuck_consuming_schedule_intents,
)
from cap_demo_runtime.service_auth import (
    SCHEDULE_ACTIVATION_CLIENT_ID,
    SCHEDULE_ACTIVATION_SCOPE,
)
from manufacturing_core.database import connect_runtime
from manufacturing_core.domain import (
    Equipment,
    Lot,
    ManufacturingRoute,
    ProductionOrderWithSchedulingFacts,
    RouteVisit,
)
from manufacturing_core.migrate import migrate
from manufacturing_core.repository import CoreRepository
from manufacturing_core.schedule_activation import (
    ActivateScheduleRequest,
    ScheduleActivationRejected,
    TrustedScheduleActivationPrincipal,
)
from manufacturing_core.schedule_source_cut import read_canonical_scheduling_source_cut
from psycopg import sql

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 31, 1, 0, tzinfo=UTC)
_BASE_HTTPX_CLIENT = httpx.Client


class _Tok:
    def token(self) -> str:
        return "tok"


class _FakeHitlVerifier:
    def __init__(self) -> None:
        self.consumed_by: dict[str, tuple[str, str]] = {}

    def verify(self, *, approval_request_id: str, binding: Any) -> dict[str, Any]:
        raise NotImplementedError

    def consume(self, *, approval_request_id: str, binding: Any) -> dict[str, Any]:
        idem = str(binding["idempotency_key"])
        if approval_request_id in self.consumed_by:
            prev_idem, _ = self.consumed_by[approval_request_id]
            if prev_idem != idem:
                raise HitlRejectedError("KEY_SWAP_REPLAY")
        sha = canonical_binding_sha256(binding)
        self.consumed_by[approval_request_id] = (idem, sha)
        return {
            "schema_version": "approval-consumption-receipt.v1",
            "consumption_id": "cons-pg-1",
            "approval_request_id": approval_request_id,
            "approval_record_ids": ["rec-pg-1"],
            "idempotency_key": idem,
            "binding_sha256": sha,
            "authenticated_consumer_id": "cap-core-approval",
            "expires_at": (NOW + timedelta(minutes=5)).isoformat(),
            "consumed_at": NOW.isoformat(),
        }


def _port(
    monkeypatch: pytest.MonkeyPatch,
    *,
    req: ActivateScheduleRequest,
    source_digest: str,
    source_revision: str,
) -> HttpScheduleActivationFactsPort:
    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/internal/v1/worlds/context/query" in url:
            return httpx.Response(
                200,
                json={
                    "world_id": "DEMO-WORLD",
                    "world_kind": "PRIMARY",
                    "simulation_run_id": "run-1",
                    "branch_id": "PRIMARY",
                    "parent_world_id": None,
                },
            )
        if "/internal/v1/schedule-validation-evidence/" in url:
            return httpx.Response(
                200,
                json={
                    "evidence_id": req.validator_evidence_id,
                    "evidence_digest": req.validator_evidence_digest,
                    "validator_id": "schedule-validator",
                    "status": "VALID",
                    "proposal_id": req.proposal_id,
                    "schedule_id": req.schedule_id,
                    "schedule_revision": req.schedule_revision,
                    "world_id": "DEMO-WORLD",
                    "run_id": "run-1",
                    "branch_id": "PRIMARY",
                    "source_revision": source_revision,
                    "source_digest": source_digest,
                    "checked_at": (NOW - timedelta(seconds=10)).isoformat(),
                },
            )
        if "/internal/v1/schedule-approval-decision-facts/" in url:
            binding_sha = canonical_binding_sha256(
                build_schedule_activation_consume_binding(
                    req,
                    requester_id="human-proposer",
                    policy_version=req.policy_revision,
                )
            )
            return httpx.Response(
                200,
                json={
                    "schema_version": "hitl.schedule-approval-decision-query.response.v1",
                    "approval_id": req.approval_id,
                    "request_revision": 1,
                    "binding_sha256": binding_sha,
                    "status": "APPROVED",
                    "proposal_id": req.proposal_id,
                    "proposal_revision": req.schedule_revision,
                    "schedule_id": req.schedule_id,
                    "schedule_revision": req.schedule_revision,
                    "world_id": "DEMO-WORLD",
                    "run_id": "run-1",
                    "branch_id": "PRIMARY",
                    "policy_revision": req.policy_revision,
                    "requester_id": "human-proposer",
                    "approver_id": "human-approver",
                    "approver_role": "MANUFACTURING_OPERATIONS",
                    "authenticated": True,
                    "human": True,
                    "approved_at": (NOW - timedelta(seconds=5)).isoformat(),
                    "expires_at": (NOW + timedelta(minutes=5)).isoformat(),
                    "decision_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                },
            )
        return httpx.Response(404)

    class _MockClient(_BASE_HTTPX_CLIENT):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs["transport"] = httpx.MockTransport(_handler)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(
        "cap_demo_runtime.schedule_activation_facts.httpx.Client", _MockClient
    )
    tok = _Tok()
    return HttpScheduleActivationFactsPort(
        connection=None,
        request=req,
        scheduler_url="http://scheduler:8088",
        validator_url="http://validator:8089",
        hitl_url="http://hitl-approval:8087",
        simulator_url="http://simulator:8085",
        scheduler_credentials=tok,
        validator_credentials=tok,
        approval_credentials=tok,
        simulator_credentials=tok,
        authority_policy=AuthorityPolicy.load_default(),
    )


def test_real_postgres_two_phase_tx_drift_replay_and_crash_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_dsn = os.environ.get("CI_PG_DSN", "").strip()
    if not admin_dsn or os.environ.get("CORE_TEST_DISPOSABLE") != "1":
        pytest.skip("requires CI_PG_DSN and CORE_TEST_DISPOSABLE=1")

    db_name = f"tx_pg_test_{uuid4().hex[:10]}"
    mig_role = f"{db_name}_mig"
    run_role = f"{db_name}_run"
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
        for role in (mig_role, run_role):
            admin.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'pw'").format(
                    sql.Identifier(role)
                )
            )
            admin.execute(
                sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                    sql.Identifier(db_name), sql.Identifier(role)
                )
            )

    base_host = admin_dsn.split("@", 1)[1].rsplit("/", 1)[0]
    db_admin_dsn = f"{admin_dsn.rsplit('/', 1)[0]}/{db_name}"
    mig_dsn = f"postgresql://{mig_role}:pw@{base_host}/{db_name}"
    runtime_dsn = f"postgresql://{run_role}:pw@{base_host}/{db_name}"

    with psycopg.connect(db_admin_dsn, autocommit=True) as dba:
        dba.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS core AUTHORIZATION {}").format(
                sql.Identifier(mig_role)
            )
        )
    migrate(mig_dsn, run_role)

    with connect_runtime(runtime_dsn) as conn, conn.transaction():
        repo = CoreRepository(conn)
        repo.insert(Equipment(id="TXPG-EQ-1", revision="eq-r1"))
        repo.insert(
            ManufacturingRoute(
                id="TXPG-RT-1",
                revision="rt-r1",
                visits=(
                    RouteVisit(
                        route_id="TXPG-RT-1",
                        id="V-1",
                        revision="v-r1",
                        operation_class_id="OP-1",
                        equipment_id="TXPG-EQ-1",
                    ),
                ),
            )
        )
        repo.insert(
            ProductionOrderWithSchedulingFacts(
                id="TXPG-ORD-1",
                revision="ord-r1",
                route_id="TXPG-RT-1",
                priority=10,
                due_at=NOW + timedelta(days=1),
            )
        )
        repo.insert(Lot(id="TXPG-LOT-1", revision="lot-r1", order_id="TXPG-ORD-1"))

    with connect_runtime(runtime_dsn) as conn, conn.transaction():
        cut = read_canonical_scheduling_source_cut(
            conn,
            world_id="DEMO-WORLD",
            run_id="run-1",
            branch_id="PRIMARY",
            lock_for_share=False,
        )

    policy_ver = AuthorityPolicy.load_default().policy_version
    principal = TrustedScheduleActivationPrincipal(
        client_id=SCHEDULE_ACTIVATION_CLIENT_ID,
        scopes=frozenset({SCHEDULE_ACTIVATION_SCOPE}),
    )

    def _req(idem: str, app_id: str, cmd_suffix: str) -> ActivateScheduleRequest:
        return ActivateScheduleRequest(
            command_id=f"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa{cmd_suffix}",
            idempotency_key=idem,
            world_id="DEMO-WORLD",
            proposal_id="proposal-pg-1",
            schedule_id="schedule-pg-1",
            schedule_revision="schedule-rev-1",
            run_id="run-1",
            branch_id="PRIMARY",
            validator_evidence_id="validation-pg-1",
            validator_evidence_digest="sha256:" + ("d" * 64),
            approval_id=app_id,
            policy_revision=policy_ver,
            expires_at=NOW + timedelta(minutes=5),
        )

    # 1. Concurrent same idempotency_key -> exactly 1 active_schedule and COMMITTED
    req_concurrent = _req("idem-pg-concurrent", "approval-pg-1", "1")
    hitl_1 = _FakeHitlVerifier()

    def _run_concurrent(_idx: int) -> str:
        fact, created = execute_two_phase_schedule_activation(
            connect=lambda: connect_runtime(runtime_dsn),
            facts_port=_port(
                monkeypatch,
                req=req_concurrent,
                source_digest=cut.source_digest,
                source_revision=cut.source_revision_id,
            ),
            request=req_concurrent,
            principal=principal,
            correlation_id="corr-pg-1",
            hitl_verifier=hitl_1,
            clock=lambda: NOW,
        )
        return f"{fact.schedule_id}:{created}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_run_concurrent, [1, 2]))
    assert sorted(outcomes) == ["schedule-pg-1:False", "schedule-pg-1:True"]

    # 2. Source drift after HITL consume -> CONSUMING stuck + key-swap replay rejected
    req_drift = _req("idem-pg-drift", "approval-pg-drift", "2")
    hitl_drift = _FakeHitlVerifier()

    class _DriftingVerifier(_FakeHitlVerifier):
        def consume(self, *, approval_request_id: str, binding: Any) -> dict[str, Any]:
            receipt = super().consume(
                approval_request_id=approval_request_id, binding=binding
            )
            with connect_runtime(runtime_dsn) as conn, conn.transaction():
                CoreRepository(conn).insert(
                    Lot(
                        id="TXPG-LOT-DRIFT",
                        revision="lot-drift-r1",
                        order_id="TXPG-ORD-1",
                    )
                )
            return receipt

    with pytest.raises(ScheduleActivationRejected, match="SOURCE_DRIFT_AFTER_CONSUME"):
        execute_two_phase_schedule_activation(
            connect=lambda: connect_runtime(runtime_dsn),
            facts_port=_port(
                monkeypatch,
                req=req_drift,
                source_digest=cut.source_digest,
                source_revision=cut.source_revision_id,
            ),
            request=req_drift,
            principal=principal,
            correlation_id="corr-pg-drift",
            hitl_verifier=_DriftingVerifier(),
            clock=lambda: NOW,
        )

    with connect_runtime(runtime_dsn) as conn, conn.transaction():
        drifted_cut = read_canonical_scheduling_source_cut(
            conn,
            world_id="DEMO-WORLD",
            run_id="run-1",
            branch_id="PRIMARY",
            lock_for_share=False,
        )
    req_swap = _req("idem-pg-swap", "approval-pg-drift", "3")
    with pytest.raises(ScheduleActivationRejected, match="APPROVAL_REPLAY_CONFLICT"):
        execute_two_phase_schedule_activation(
            connect=lambda: connect_runtime(runtime_dsn),
            facts_port=_port(
                monkeypatch,
                req=req_swap,
                source_digest=drifted_cut.source_digest,
                source_revision=drifted_cut.source_revision_id,
            ),
            request=req_swap,
            principal=principal,
            correlation_id="corr-pg-swap",
            hitl_verifier=hitl_drift,
            clock=lambda: NOW,
        )

    with connect_runtime(runtime_dsn) as conn:
        stuck = reconcile_stuck_consuming_schedule_intents(
            conn,
            now=NOW + timedelta(minutes=10),
            grace_seconds=60,
        )
        assert any(row["idempotency_key"] == "idem-pg-drift" for row in stuck)

    # 3. Crash after HITL consume + safe idempotent retry
    req_crash = _req("idem-pg-crash", "approval-pg-crash", "4")
    hitl_crash = _FakeHitlVerifier()
    crash_flag = {"fail": True}

    def _connect_with_crash() -> Any:
        conn = connect_runtime(runtime_dsn)
        if crash_flag["fail"] and hitl_crash.consumed_by.get("approval-pg-crash"):
            crash_flag["fail"] = False
            conn.close()
            raise RuntimeError("SIMULATED_CRASH_AFTER_HITL_CONSUME")
        return conn

    with pytest.raises(RuntimeError, match="SIMULATED_CRASH_AFTER_HITL_CONSUME"):
        execute_two_phase_schedule_activation(
            connect=_connect_with_crash,
            facts_port=_port(
                monkeypatch,
                req=req_crash,
                source_digest=drifted_cut.source_digest,
                source_revision=drifted_cut.source_revision_id,
            ),
            request=req_crash,
            principal=principal,
            correlation_id="corr-pg-crash",
            hitl_verifier=hitl_crash,
            clock=lambda: NOW,
        )

    fact_crash, created_crash = execute_two_phase_schedule_activation(
        connect=lambda: connect_runtime(runtime_dsn),
        facts_port=_port(
            monkeypatch,
            req=req_crash,
            source_digest=drifted_cut.source_digest,
            source_revision=drifted_cut.source_revision_id,
        ),
        request=req_crash,
        principal=principal,
        correlation_id="corr-pg-crash",
        hitl_verifier=hitl_crash,
        clock=lambda: NOW,
    )
    assert created_crash is True
    assert fact_crash.schedule_id == "schedule-pg-1"
