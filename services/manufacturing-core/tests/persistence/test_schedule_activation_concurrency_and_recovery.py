"""Real PostgreSQL 18 concurrency, phantom-INSERT lock, and HITL/Core TX recovery tests."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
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
from conftest import Database
from manufacturing_core.database import connect_runtime
from manufacturing_core.domain import (
    Equipment,
    Lot,
    ManufacturingRoute,
    ProductionOrderWithSchedulingFacts,
    RouteVisit,
)
from manufacturing_core.repository import CoreRepository
from manufacturing_core.schedule_activation import (
    ActivateScheduleRequest,
    ScheduleActivationRejected,
    TrustedScheduleActivationPrincipal,
)
from manufacturing_core.schedule_source_cut import read_canonical_scheduling_source_cut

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


def _seed_canonical_baseline(dsn: str, prefix: str) -> None:
    with connect_runtime(dsn) as conn, conn.transaction():
        repo = CoreRepository(conn)
        repo.insert(Equipment(id=f"{prefix}-EQ-1", revision="eq-r1"))
        repo.insert(
            ManufacturingRoute(
                id=f"{prefix}-RT-1",
                revision="rt-r1",
                visits=(
                    RouteVisit(
                        route_id=f"{prefix}-RT-1",
                        id="V-1",
                        revision="v-r1",
                        operation_class_id="OP-1",
                        equipment_id=f"{prefix}-EQ-1",
                    ),
                ),
            )
        )
        repo.insert(
            ProductionOrderWithSchedulingFacts(
                id=f"{prefix}-ORD-1",
                revision="ord-r1",
                route_id=f"{prefix}-RT-1",
                priority=10,
                due_at=NOW + timedelta(days=1),
            )
        )
        repo.insert(
            Lot(
                id=f"{prefix}-LOT-1",
                revision="lot-r1",
                order_id=f"{prefix}-ORD-1",
            )
        )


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


def test_phantom_insert_is_blocked_while_source_cut_holds_shared_lock(
    database: Database,
) -> None:
    _seed_canonical_baseline(database.runtime_dsn, "PHANTOM")
    reader_acquired = threading.Event()
    writer_finished = threading.Event()
    events: list[str] = []

    def _reader() -> None:
        with connect_runtime(database.runtime_dsn) as conn, conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cut1 = read_canonical_scheduling_source_cut(
                conn,
                world_id="DEMO-WORLD",
                run_id="run-1",
                branch_id="PRIMARY",
                lock_for_share=True,
            )
            reader_acquired.set()
            time.sleep(0.25)
            cut2 = read_canonical_scheduling_source_cut(
                conn,
                world_id="DEMO-WORLD",
                run_id="run-1",
                branch_id="PRIMARY",
                lock_for_share=True,
            )
            assert cut1.source_digest == cut2.source_digest
            assert not writer_finished.is_set()
            events.append("reader_committed")

    def _writer() -> None:
        assert reader_acquired.wait(timeout=5.0)
        with connect_runtime(database.runtime_dsn) as conn, conn.transaction():
            CoreRepository(conn).insert(
                Lot(
                    id="PHANTOM-LOT-2",
                    revision="lot-r2",
                    order_id="PHANTOM-ORD-1",
                )
            )
        writer_finished.set()
        events.append("writer_committed")

    t_reader = threading.Thread(target=_reader)
    t_writer = threading.Thread(target=_writer)
    t_reader.start()
    t_writer.start()
    t_reader.join(timeout=10.0)
    t_writer.join(timeout=10.0)

    assert events == ["reader_committed", "writer_committed"]


def test_real_postgres_two_phase_tx_drift_replay_and_concurrent_idempotency(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_canonical_baseline(database.runtime_dsn, "TXPG")
    with connect_runtime(database.runtime_dsn) as conn, conn.transaction():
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

    # 1. Concurrent same idempotency_key -> exactly 1 active_schedule and 1 outbox row
    req_concurrent = _req("idem-pg-concurrent", "approval-pg-1", "1")
    hitl_1 = _FakeHitlVerifier()

    def _run_concurrent(_idx: int) -> str:
        fact, created = execute_two_phase_schedule_activation(
            connect=lambda: connect_runtime(database.runtime_dsn),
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

    with connect_runtime(database.runtime_dsn) as conn:
        intent = conn.execute(
            "SELECT status FROM core.approval_execution_intent WHERE idempotency_key = %s",
            ("idem-pg-concurrent",),
        ).fetchone()
        assert intent is not None and intent["status"] == "COMMITTED"

    # 2. Source drift between HITL consume and TX2 -> CONSUMING stuck + replay blocked
    req_drift = _req("idem-pg-drift", "approval-pg-drift", "2")
    hitl_drift = _FakeHitlVerifier()

    class _DriftingVerifier(_FakeHitlVerifier):
        def consume(self, *, approval_request_id: str, binding: Any) -> dict[str, Any]:
            receipt = super().consume(
                approval_request_id=approval_request_id, binding=binding
            )
            with connect_runtime(database.runtime_dsn) as conn, conn.transaction():
                CoreRepository(conn).insert(
                    Lot(
                        id="TXPG-LOT-DRIFT",
                        revision="lot-drift-r1",
                        order_id="TXPG-ORD-1",
                    )
                )
            return receipt

    drift_verifier = _DriftingVerifier()
    with pytest.raises(ScheduleActivationRejected, match="SOURCE_DRIFT_AFTER_CONSUME"):
        execute_two_phase_schedule_activation(
            connect=lambda: connect_runtime(database.runtime_dsn),
            facts_port=_port(
                monkeypatch,
                req=req_drift,
                source_digest=cut.source_digest,
                source_revision=cut.source_revision_id,
            ),
            request=req_drift,
            principal=principal,
            correlation_id="corr-pg-drift",
            hitl_verifier=drift_verifier,
            clock=lambda: NOW,
        )

    # Re-read drifted cut; key-swap replay with same approval_id is rejected
    with connect_runtime(database.runtime_dsn) as conn, conn.transaction():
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
            connect=lambda: connect_runtime(database.runtime_dsn),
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

    with connect_runtime(database.runtime_dsn) as conn:
        stuck = reconcile_stuck_consuming_schedule_intents(
            conn,
            now=NOW + timedelta(minutes=10),
            grace_seconds=60,
        )
        assert any(row["idempotency_key"] == "idem-pg-drift" for row in stuck)

    # 3. Crash after HITL consume + safe idempotent retry with same idempotency_key
    req_crash = _req("idem-pg-crash", "approval-pg-crash", "4")
    hitl_crash = _FakeHitlVerifier()
    crash_flag = {"fail": True}

    def _connect_with_crash() -> Any:
        conn = connect_runtime(database.runtime_dsn)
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
        connect=lambda: connect_runtime(database.runtime_dsn),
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
    with connect_runtime(database.runtime_dsn) as conn:
        row = conn.execute(
            "SELECT status FROM core.approval_execution_intent WHERE idempotency_key = %s",
            ("idem-pg-crash",),
        ).fetchone()
        assert row is not None and row["status"] == "COMMITTED"
