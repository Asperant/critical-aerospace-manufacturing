"""Temporal runtime & workflow history producer unit tests (WP-AUTO-006)."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from automation import history_producer, history_worker
from automation.history_producer import (
    PostgresApprovalAuditLookup,
    TemporalWorkflowHistoryProducer,
)
from automation.history_store import UpsertOutcome
from automation.history_worker import build_runtime_worker, resolve_worker_config
from automation.model import ActionBinding, StateRevision
from automation.temporal_workflow import (
    STATE_QUERY,
    TRANSITIONS_QUERY,
    ProtectedActionWorkflow,
    StateSnapshot,
)
from automation.worker import start_protected_action
from automation.workflow_context import WorkflowContext
from automation.workflow_history import (
    ApprovalAuditLink,
    InMemoryWorkflowHistoryStore,
    WorkflowHistoryBindingError,
    WorkflowHistoryProjection,
    validate_projection_transition,
    verify_projection_digests,
)
from cap_observability.standard import check_log_record
from temporal_server import Engine
from temporalio.worker import Replayer
from test_temporal_workflow import live, now, request_for


class _RecordingHistoryStore(InMemoryWorkflowHistoryStore):
    def upsert_history(
        self, projection: WorkflowHistoryProjection
    ) -> tuple[UpsertOutcome, WorkflowHistoryProjection]:
        verify_projection_digests(projection)
        key = (projection.workflow_id, projection.run_id)
        existing = self.get(*key)
        if existing is not None:
            if validate_projection_transition(existing, projection):
                return UpsertOutcome.DUPLICATE_NOOP, existing
            self.record_history(projection)
            return UpsertOutcome.UPDATED, projection
        self.record_history(projection)
        return UpsertOutcome.INSERTED, projection


class _StubApprovalLookup:
    def __init__(self, link: ApprovalAuditLink, branch_id: str | None) -> None:
        self._link = link
        self._branch_id = branch_id

    def lookup(
        self, binding: ActionBinding
    ) -> tuple[ApprovalAuditLink | None, str | None]:
        assert binding.world_id == self._link.world_id
        return self._link, self._branch_id


def test_temporal_producer_captures_real_transitions_and_branch_idempotently(
    engine: Engine,
) -> None:
    f = live()
    base_req = request_for(f)
    branched_ctx = replace(base_req.context, branch_id="branch-alpha")
    req = replace(base_req, context=branched_ctx)

    t0 = now()
    approval_link = ApprovalAuditLink(
        approval_request_id="apr-temp-1",
        approval_revision=1,
        decision="APPROVED",
        decided_by="operator-1",
        decided_at=t0 - timedelta(minutes=5),
        binding_digest="sha256:" + "c" * 64,
        approval_record_ref="rec-temp-1",
        world_id=req.binding.world_id,
        action_id=req.binding.action_id,
    )
    store = _RecordingHistoryStore()

    async def exercise() -> None:
        queue = f"q-auto006-{uuid.uuid4()}"
        async with build_runtime_worker(
            engine.env.client,
            task_queue=queue,
            activities=f.activities(),
            clock=now,
        ):
            handle = await start_protected_action(
                engine.env.client, req, task_queue=queue
            )
            for _ in range(400):
                seen = await handle.query(ProtectedActionWorkflow.lifecycle)
                if seen.count("WAITING:WAITING_FOR_APPROVAL") >= 1:
                    break
                await asyncio.sleep(0.025)
            await handle.signal(ProtectedActionWorkflow.decision_recorded, "req-1")
            result = await handle.result()
            assert result.outcome is not None

            history = await handle.fetch_history()
            await Replayer(workflows=[ProtectedActionWorkflow]).replay_workflow(history)

            snap: StateSnapshot = await handle.query(
                STATE_QUERY, result_type=StateSnapshot
            )
            assert snap.branch_id == "branch-alpha"
            transitions: list[dict[str, Any]] = await handle.query(TRANSITIONS_QUERY)
            assert len(transitions) >= 4
            assert all(str(item["recorded_at"]).endswith("Z") for item in transitions)

            producer = TemporalWorkflowHistoryProducer(
                client=engine.env.client,
                store=store,  # type: ignore[arg-type]
                approval_lookup=_StubApprovalLookup(approval_link, "branch-alpha"),
                clock=now,
            )
            first_status, first_proj = await producer.sync_workflow_run(
                handle.id, run_id=handle.result_run_id
            )
            assert first_status is UpsertOutcome.INSERTED
            assert first_proj.branch_id == "branch-alpha"
            assert first_proj.approval_link == approval_link
            assert len(first_proj.timeline) == len(transitions)

            # Duplicate sync must be an idempotent no-op with identical digests
            dup_status, dup_proj = await producer.sync_workflow_run(
                handle.id, run_id=handle.result_run_id
            )
            assert dup_status is UpsertOutcome.DUPLICATE_NOOP
            assert dup_proj.content_digest == first_proj.content_digest
            assert dup_proj.v2_content_digest == first_proj.v2_content_digest

            # Branch conflict between WorkflowContext and ApprovalRequest fails closed
            mismatched = TemporalWorkflowHistoryProducer(
                client=engine.env.client,
                store=store,  # type: ignore[arg-type]
                approval_lookup=_StubApprovalLookup(approval_link, "branch-beta"),
                clock=now,
            )
            with pytest.raises(
                WorkflowHistoryBindingError, match="AUTHORITATIVE_BRANCH_MISMATCH"
            ):
                await mismatched.sync_workflow_run(
                    handle.id, run_id=handle.result_run_id
                )

    engine.run(exercise())


def test_history_worker_logs_sync_outcomes_and_failures_without_secrets(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    secret_dsn = "postgresql://runtime:hunter2@postgres:5432/cap"
    workflow_id = "cap-action-" + "a" * 64
    monkeypatch.setenv("CAP_ENVIRONMENT_CLASS", "LOCAL")
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.setenv("CAP_TEMPORAL_ADDRESS", "temporal:7233")
    monkeypatch.setenv("CAP_AUTOMATION_HISTORY_DSN", secret_dsn)
    root = logging.getLogger()
    level = root.level
    run_ids: list[str] = []

    class _Info:
        def __init__(self, run_id: str) -> None:
            self.id = workflow_id
            self.run_id = run_id

    class _Client:
        async def list_workflows(self, _query: str):
            for run_id in run_ids:
                yield _Info(run_id)

    class _Projection:
        correlation_id = "corr-run-1"
        world_id = "DEMO-WORLD"
        simulation_run_id = None

        def __init__(self) -> None:
            self.workflow_id = workflow_id
            self.run_id = "run-1"

    async def sync_one(_self: object, _workflow_id: str, *, run_id: str):
        if run_id == "run-2":
            raise RuntimeError(secret_dsn)
        return UpsertOutcome.INSERTED, _Projection()

    async def cycle(**_: object) -> list[UpsertOutcome]:
        producer = TemporalWorkflowHistoryProducer(
            client=_Client(),  # type: ignore[arg-type]
            store=None,  # type: ignore[arg-type]
        )
        return await producer.sync_recent_runs()

    monkeypatch.setattr(TemporalWorkflowHistoryProducer, "sync_workflow_run", sync_one)
    monkeypatch.setattr(history_worker, "run_sync_cycle", cycle)
    try:
        run_ids[:] = ["run-1"]
        assert history_worker.main(["--once"]) == 0
        run_ids[:] = ["run-2"]
        assert history_worker.main(["--once"]) == 2
    finally:
        root.setLevel(level)

    captured = capsys.readouterr()
    records = [json.loads(line) for line in captured.out.splitlines()]
    events = [r for r in records if r["event_name"].startswith("automation.")]
    assert [check_log_record(r) for r in events] == [[]] * 4
    synced, completed, run_failed, cycle_failed = events
    assert synced["correlation_id"] == "corr-run-1"
    assert completed["attributes"]["inserted_count"] == 1
    assert run_failed["workflow_instance_id"] == workflow_id
    assert cycle_failed["event_name"] == "automation.history_sync_failed"
    assert cycle_failed["error_type"] == "RuntimeError"
    assert "hunter2" not in captured.out + captured.err


def test_history_worker_config_fails_closed_without_env() -> None:
    with pytest.raises(ValueError, match="CAP_TEMPORAL_ADDRESS"):
        resolve_worker_config({})
    assert (
        WorkflowContext(
            world_id="DEMO-WORLD",
            correlation_id="corr-1",
            causation_id=None,
            trace_id="trace-1",
            utc_time=now(),
            branch_id=None,
        ).branch_id
        is None
    )


class _FakeApprovalConnection:
    """Stands in for both the psycopg connection and the cursor it returns."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self.queries: list[tuple[str, tuple[Any, ...]]] = []

    def __enter__(self) -> _FakeApprovalConnection:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def execute(self, query: str, params: tuple[Any, ...]) -> _FakeApprovalConnection:
        self.queries.append((query, params))
        return self

    def fetchall(self) -> list[dict[str, Any]]:
        return self._rows


def _lookup_binding() -> ActionBinding:
    return ActionBinding(
        action_id="act-lookup-1",
        world_id="WORLD-LOOKUP",
        environment_id="ENV-LOOKUP",
        proposal_id="prop-lookup-1",
        proposal_revision="prop-r1",
        plan_id="plan-lookup-1",
        plan_digest="sha256:" + "a" * 64,
        plan_producer_id="scheduler-service",
        command_type="PlaceHold",
        command_version=1,
        target_type="Lot",
        target_id="LOT-7",
        command_digest="sha256:" + "b" * 64,
        state_basis=(
            StateRevision(entity_type="Lot", entity_id="LOT-7", revision="lot-r9"),
        ),
    )


def _approval_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "approval_record_id": "rec-lookup-1",
        "approval_request_id": "apr-lookup-1",
        "actor_id": "operator-lookup",
        "decision": "APPROVED",
        "recorded_at": datetime(
            2026, 12, 22, 15, 30, tzinfo=timezone(timedelta(hours=3))
        ),
        "world_id": "WORLD-LOOKUP",
        "environment_id": "ENV-LOOKUP",
        "proposal_ref": "prop-lookup-1",
        "command_sha256": "b" * 64,
        "revision_binding_sha256": "c" * 64,
        "record_json": json.dumps({"approval_revision": 3}),
        "binding_json": {"branch_id": "branch-lookup"},
    }
    row.update(overrides)
    return row


def _run_lookup(
    monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]]
) -> tuple[ApprovalAuditLink | None, str | None]:
    connection = _FakeApprovalConnection(rows)
    monkeypatch.setattr(
        history_producer, "connect_runtime", lambda *_a, **_k: connection
    )
    try:
        return PostgresApprovalAuditLookup("dbname=unused").lookup(_lookup_binding())
    finally:
        # The query scope must hold for every outcome, including the failures.
        [(query, params)] = connection.queries
        sql = " ".join(query.split())
        assert (
            "WHERE r.world_id = %s AND r.environment_id = %s "
            "AND r.proposal_ref = %s ORDER BY"
        ) in sql
        assert sql.endswith("LIMIT 2")
        assert params == ("WORLD-LOOKUP", "ENV-LOOKUP", "prop-lookup-1")


def test_approval_lookup_without_rows_returns_no_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _run_lookup(monkeypatch, []) == (None, None)


def test_approval_lookup_maps_exact_row_and_request_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    link, branch_id = _run_lookup(monkeypatch, [_approval_row()])

    assert link == ApprovalAuditLink(
        approval_request_id="apr-lookup-1",
        approval_revision=3,
        decision="APPROVED",
        decided_by="operator-lookup",
        decided_at=datetime(2026, 12, 22, 12, 30, tzinfo=UTC),
        binding_digest="sha256:" + "c" * 64,
        approval_record_ref="rec-lookup-1",
        world_id="WORLD-LOOKUP",
        action_id="act-lookup-1",
    )
    assert link is not None
    assert link.decided_at.utcoffset() == timedelta(0)
    assert branch_id == "branch-lookup"


def test_approval_lookup_rejects_command_digest_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(
        WorkflowHistoryBindingError,
        match="command_sha256 disagrees with ActionBinding",
    ):
        _run_lookup(monkeypatch, [_approval_row(command_sha256="d" * 64)])


def test_approval_lookup_fails_closed_on_multiple_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [_approval_row(), _approval_row(approval_record_id="rec-lookup-2")]
    with pytest.raises(WorkflowHistoryBindingError, match="ambiguous approval records"):
        _run_lookup(monkeypatch, rows)
