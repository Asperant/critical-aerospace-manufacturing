"""Temporal runtime & workflow history producer unit tests (WP-AUTO-006)."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from automation.history_producer import TemporalWorkflowHistoryProducer
from automation.history_store import UpsertOutcome
from automation.history_worker import build_runtime_worker, resolve_worker_config
from automation.model import ActionBinding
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
