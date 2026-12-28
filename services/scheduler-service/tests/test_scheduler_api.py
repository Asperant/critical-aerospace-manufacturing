"""WP-SCH-002 / WP-SCH-006 Scheduler runtime producer & dispatch-facts API tests."""

from __future__ import annotations

import sys
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from cap_service_auth import ServiceAuthError, ServicePrincipal
from fastapi.testclient import TestClient
from manufacturing_scheduler.api import (
    CANDIDATE_GENERATE_SCOPE,
    DISPATCH_FACTS_SCOPE,
    SCHEDULER_AUDIENCE,
    create_scheduler_app,
)
from manufacturing_scheduler.migrate import VERSION, migrate
from manufacturing_scheduler.store import (
    DispatchFactQuery,
    DispatchFactRecord,
    PostgresSchedulerStore,
    SchedulerPersistenceError,
)

NOW = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)


class _FakeVerifier:
    def __init__(
        self,
        *,
        client_id: str = "cap-automation-policy-reader",
        audience: str = SCHEDULER_AUDIENCE,
        scopes: frozenset[str] = frozenset({DISPATCH_FACTS_SCOPE}),
        allowed: bool = True,
    ) -> None:
        self.client_id = client_id
        self.audience = audience
        self.scopes = scopes
        self.allowed = allowed

    def verify(self, token: str) -> ServicePrincipal:
        if token != "accepted" or not self.allowed:
            raise ServiceAuthError("TOKEN_REJECTED")
        return ServicePrincipal(
            client_id=self.client_id,
            subject="svc-subject",
            audience=self.audience,
            scopes=self.scopes,
            expires_at=NOW + timedelta(minutes=10),
        )


class _InMemoryStore:
    def __init__(self) -> None:
        self.plans: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        self.facts: dict[tuple[str, str, str, str, str, str], DispatchFactRecord] = {}

    def save_candidate(
        self,
        *,
        world_id: str,
        run_id: str,
        branch_id: str,
        plan_id: str,
        plan_digest: str,
        incident_id: str,
        source_snapshot_revision: str,
        source_revision: str,
        recommended_candidate_id: str,
        generated_at: datetime,
        valid_until: datetime,
        plan_wire: Any,
        dispatch_facts: tuple[DispatchFactRecord, ...],
    ) -> None:
        key = (world_id, run_id, branch_id, plan_id)
        existing = self.plans.get(key)
        if existing is not None:
            if existing["plan_digest"] != plan_digest:
                raise SchedulerPersistenceError("PLAN_DIGEST_CONFLICT")
            return
        self.plans[key] = {
            "contract": "scheduler.recovery-plan.v1",
            "authority": "CANDIDATE_ONLY",
            "world_id": world_id,
            "run_id": run_id,
            "branch_id": branch_id,
            "plan_id": plan_id,
            "plan_digest": plan_digest,
            "recovery_plan": dict(plan_wire),
        }
        for fact in dispatch_facts:
            fkey = (
                fact.world_id,
                fact.proposal_id,
                fact.proposal_revision,
                fact.plan_id,
                fact.plan_digest,
                fact.lot_id,
            )
            self.facts[fkey] = fact

    def read_dispatch_facts(self, query: DispatchFactQuery) -> DispatchFactRecord:
        fkey = (
            query.world_id,
            query.proposal_id,
            query.proposal_revision,
            query.plan_id,
            query.plan_digest,
            query.lot_id,
        )
        record = self.facts.get(fkey)
        if record is None:
            raise SchedulerPersistenceError("DISPATCH_FACTS_NOT_FOUND")
        if record.valid_until <= NOW:
            raise SchedulerPersistenceError("DISPATCH_FACTS_EXPIRED")
        return record

    def read_recovery_plan(
        self, *, world_id: str, run_id: str, branch_id: str, plan_id: str
    ) -> dict[str, Any]:
        plan = self.plans.get((world_id, run_id, branch_id, plan_id))
        if plan is None:
            raise SchedulerPersistenceError("RECOVERY_PLAN_NOT_FOUND")
        return plan


def _snapshot_payload(
    *, world_id: str = "DEMO-WORLD", freshness_status: str = "FRESH"
) -> dict[str, Any]:
    return {
        "contract_version": "core.scheduling-snapshot.v1",
        "world_id": world_id,
        "snapshot_revision": "snap-rev-001",
        "generated_at": "2026-12-23T02:59:00Z",
        "freshness": {
            "status": freshness_status,
            "valid_until": "2026-12-23T04:00:00Z",
        },
        "lots": [
            {
                "id": "DEMO-LOT-001",
                "revision": "lot-rev-1",
                "route_position": {
                    "route_id": "DEMO-ROUTE",
                    "visit_id": "DEMO-VISIT-1",
                    "position": 1,
                    "operation_class_id": "ROUGH-MACHINING",
                },
                "priority": 50,
                "due_at": "2026-12-23T06:00:00Z",
                "eligible_equipment_ids": ["DEMO-CNC-01"],
            }
        ],
        "equipment": [
            {
                "id": "DEMO-CNC-01",
                "revision": "equipment-rev-1",
                "maintenance_state": "AVAILABLE",
            }
        ],
        "current_schedule_version": "sched-v0",
    }


def _gen_payload(*, snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "world_id": "DEMO-WORLD",
        "run_id": "run-sch-001",
        "branch_id": "PRIMARY",
        "incident_id": "inc-001",
        "recovery_plan_id": "plan-001",
        "proposal_id": "prop-001",
        "proposal_revision": "prop-r1",
        "source_revision": "src-r1",
        "schedule_id": "sched-001",
        "schedule_revision": "sched-r1",
        "planning_snapshot": snapshot or _snapshot_payload(),
        "duration_ticks_by_visit": {"DEMO-VISIT-1": 15},
        "route_revisions_by_id": {"DEMO-ROUTE": "route-rev-1"},
        "operation_revisions_by_visit": {"DEMO-VISIT-1": "visit-rev-1"},
    }


def test_candidate_generation_persists_plan_with_validation_not_run_and_serves_dispatch_facts() -> (
    None
):
    store = _InMemoryStore()
    app = create_scheduler_app(
        store,
        fact_reader_verifier=_FakeVerifier(),
        generator_verifier=_FakeVerifier(
            client_id="cap-scheduler-candidate-generator",
            scopes=frozenset({CANDIDATE_GENERATE_SCOPE}),
        ),
        clock=lambda: NOW,
    )
    client = TestClient(app)

    assert client.get("/healthz").status_code == 200
    assert (
        client.post("/internal/v1/recovery-plans", json=_gen_payload()).status_code
        == 401
    )

    created = client.post(
        "/internal/v1/recovery-plans",
        json=_gen_payload(),
        headers={"Authorization": "Bearer accepted"},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["authority"] == "CANDIDATE_ONLY"
    assert body["plan_digest"].startswith("sha256:")
    candidate = body["recovery_plan"]["candidate_schedules"][0]
    assert candidate["validation_result"]["status"] == "NOT_RUN"
    assert body["dispatch_fact_count"] == 1

    # Query GET /internal/v1/dispatch-facts with exact AuthenticatedFactReader contract
    query_params = {
        "world_id": "DEMO-WORLD",
        "environment_id": "local-dev",
        "proposal_id": "prop-001",
        "proposal_revision": "prop-r1",
        "plan_id": "plan-001",
        "plan_digest": body["plan_digest"],
        "lot_id": "DEMO-LOT-001",
    }
    assert (
        client.get("/internal/v1/dispatch-facts", params=query_params).status_code
        == 401
    )
    facts_resp = client.get(
        "/internal/v1/dispatch-facts",
        params=query_params,
        headers={"Authorization": "Bearer accepted"},
    )
    assert facts_resp.status_code == 200
    facts_json = facts_resp.json()
    assert facts_json["contract_version"] == "scheduler.dispatch-facts-query.v1"
    assert facts_json["query_binding"] == query_params
    assert facts_json["facts"]["producer_id"] == "manufacturing-scheduler"
    assert facts_json["facts"]["run_id"] == "run-sch-001"
    assert facts_json["facts"]["branch_id"] == "PRIMARY"

    # Interoperability with Automation AuthenticatedFactReader parser
    for extra in (
        Path(__file__).resolve().parents[2] / "automation/src",
        Path(__file__).resolve().parents[3] / "packages/authority-policy/src",
    ):
        extra_str = str(extra)
        if extra_str not in sys.path:
            sys.path.insert(0, extra_str)
    from automation.policy_context_runtime import (  # type: ignore[import-not-found]
        ScheduleDispatchFacts,
        _decode_fact,
    )

    parsed = cast(
        ScheduleDispatchFacts | None,
        _decode_fact(ScheduleDispatchFacts, facts_json["facts"]),
    )
    assert parsed is not None
    assert parsed.resource_id == "DEMO-CNC-01"
    assert parsed.run_id == "run-sch-001"
    assert parsed.branch_id == "PRIMARY"

    fetched_plan = client.get(
        "/internal/v1/recovery-plans/plan-001",
        params={
            "world_id": "DEMO-WORLD",
            "run_id": "run-sch-001",
            "branch_id": "PRIMARY",
        },
        headers={"Authorization": "Bearer accepted"},
    )
    assert fetched_plan.status_code == 200
    assert fetched_plan.json()["plan_digest"] == body["plan_digest"]


def test_rejects_stale_snapshot_wrong_client_and_missing_facts() -> None:
    store = _InMemoryStore()
    app = create_scheduler_app(
        store,
        fact_reader_verifier=_FakeVerifier(client_id="cap-unauthorized"),
        generator_verifier=_FakeVerifier(
            client_id="cap-scheduler-candidate-generator",
            scopes=frozenset({CANDIDATE_GENERATE_SCOPE}),
        ),
        clock=lambda: NOW,
    )
    client = TestClient(app)
    stale = client.post(
        "/internal/v1/recovery-plans",
        json=_gen_payload(snapshot=_snapshot_payload(freshness_status="STALE")),
        headers={"Authorization": "Bearer accepted"},
    )
    assert stale.status_code == 422

    wrong_client = client.get(
        "/internal/v1/dispatch-facts",
        params={
            "world_id": "DEMO-WORLD",
            "environment_id": "local-dev",
            "proposal_id": "prop-001",
            "proposal_revision": "prop-r1",
            "plan_id": "plan-001",
            "plan_digest": "sha256:" + "0" * 64,
            "lot_id": "DEMO-LOT-001",
        },
        headers={"Authorization": "Bearer accepted"},
    )
    assert wrong_client.status_code == 401


def test_postgres_store_read_only_and_migration_grants() -> None:
    seen_sql: list[str] = []

    class _FakeCur:
        def __init__(self, row: object) -> None:
            self._row = row

        def fetchone(self) -> object:
            return self._row

    class _FakeMigConn:
        info: Any = SimpleNamespace(
            transaction_status=2,  # INTRANS
            server_version=180000,
        )

        def execute(self, stmt: Any, params: Any = ()) -> _FakeCur:
            text = str(stmt)
            seen_sql.append(text)
            if "WHERE rolname = current_user" in text:
                return _FakeCur(
                    {
                        "rolsuper": False,
                        "rolcreatedb": False,
                        "rolcreaterole": False,
                        "rolreplication": False,
                        "rolbypassrls": False,
                    }
                )
            if "WHERE rolname = %s" in text:
                return _FakeCur(
                    {
                        "rolname": params[0],
                        "rolsuper": False,
                        "rolcreatedb": False,
                        "rolcreaterole": False,
                        "rolreplication": False,
                        "rolbypassrls": False,
                        "member": False,
                        "reverse_member": False,
                    }
                )
            if "to_regclass" in text:
                return _FakeCur({"ledger": None})
            return _FakeCur(None)

    from psycopg.pq import TransactionStatus

    conn = _FakeMigConn()
    conn.info.transaction_status = TransactionStatus.INTRANS
    assert (
        migrate(
            cast(Any, conn), "cap_scheduler_runtime", reader_role="cap_scheduler_reader"
        )
        is True
    )
    assert any("GRANT SELECT, INSERT ON TABLE scheduler" in s for s in seen_sql)
    assert any("GRANT SELECT ON TABLE scheduler" in s for s in seen_sql)

    # PostgresSchedulerStore read-only transaction enforcement
    ro_stmts: list[str] = []

    class _FakeRoConn:
        def __enter__(self) -> _FakeRoConn:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def transaction(self) -> Any:
            return nullcontext()

        def execute(self, sql_text: str, _params: Any = ()) -> _FakeCur:
            ro_stmts.append(sql_text)
            return _FakeCur(None)

    pg_store = PostgresSchedulerStore(
        lambda: cast(Any, _FakeRoConn()), clock=lambda: NOW
    )
    with pytest.raises(SchedulerPersistenceError, match="DISPATCH_FACTS_NOT_FOUND"):
        pg_store.read_dispatch_facts(
            DispatchFactQuery(
                world_id="DEMO-WORLD",
                environment_id="local",
                proposal_id="p1",
                proposal_revision="r1",
                plan_id="plan-1",
                plan_digest="sha256:" + "0" * 64,
                lot_id="lot-1",
            )
        )
    assert ro_stmts[0] == "SET TRANSACTION READ ONLY"
    assert VERSION == "0001_scheduler_candidates"
