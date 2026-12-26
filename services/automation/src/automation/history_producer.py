"""Temporal-derived workflow history producer and approval audit linker (WP-AUTO-006)."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Protocol, cast

from cap_event_consumer.database import connect_runtime
from temporalio.api.enums.v1 import EventType
from temporalio.client import (
    Client,
    WorkflowHandle,
    WorkflowQueryFailedError,
    WorkflowQueryRejectedError,
)
from temporalio.service import RPCError

from automation.approval_request import ScheduleApprovalBindingV1
from automation.history_store import PostgresWorkflowHistoryStore, UpsertOutcome
from automation.model import ActionBinding, StateRevision
from automation.temporal_workflow import (
    TRANSITIONS_QUERY,
    WORKFLOW_NAME,
    ProtectedActionInput,
)
from automation.workflow_context import WorkflowContext
from automation.workflow_history import (
    ApprovalAuditLink,
    WorkflowHistoryBindingError,
    WorkflowHistoryError,
    WorkflowHistoryProjection,
    WorkflowTimelineEntry,
    build_workflow_history_projection,
    resolve_authoritative_branch_id,
)
from automation.workflow_state import WorkflowStateRecord, read_workflow_state

LOGGER = logging.getLogger("automation.history_worker")


class ApprovalAuditLookup(Protocol):
    """Read-only lookup resolving HITL ApprovalRecord & request branch provenance."""

    def lookup(
        self, binding: ActionBinding
    ) -> tuple[ApprovalAuditLink | None, str | None]: ...


class PostgresApprovalAuditLookup:
    """Queries audit.approval_records + audit.approval_requests for exact ActionBinding."""

    def __init__(self, dsn: str) -> None:
        if not dsn.strip():
            raise WorkflowHistoryError("CAP_APPROVAL_AUDIT_DSN is required")
        self._dsn = dsn

    def lookup(
        self, binding: ActionBinding
    ) -> tuple[ApprovalAuditLink | None, str | None]:
        expected_cmd_hex = binding.command_digest.removeprefix("sha256:")
        with connect_runtime(
            self._dsn, application_name="automation-approval-lookup"
        ) as connection:
            rows = connection.execute(
                """
                SELECT r.approval_record_id,
                           r.approval_request_id,
                           r.actor_id,
                           r.decision,
                           r.recorded_at,
                           r.world_id,
                           r.environment_id,
                           r.proposal_ref,
                           r.command_sha256,
                           r.revision_binding_sha256,
                           r.record_json,
                           req.binding_json
                    FROM audit.approval_records AS r
                    LEFT JOIN audit.approval_requests AS req
                      ON req.approval_request_id = r.approval_request_id
                    WHERE r.world_id = %s
                      AND r.environment_id = %s
                      AND r.proposal_ref = %s
                    ORDER BY r.recorded_at DESC, r.approval_record_id DESC
                    LIMIT 2
                    """,
                (
                    binding.world_id,
                    binding.environment_id,
                    binding.proposal_id,
                ),
            ).fetchall()
        if not rows:
            return None, None
        if len(rows) > 1:
            raise WorkflowHistoryBindingError(
                "ambiguous approval records match workflow proposal"
            )
        row = rows[0]
        cmd_hex = row.get("command_sha256")
        if cmd_hex is not None and cmd_hex != expected_cmd_hex:
            raise WorkflowHistoryBindingError(
                "approval record command_sha256 disagrees with ActionBinding"
            )
        record_json = row.get("record_json")
        if isinstance(record_json, str):
            record_json = json.loads(record_json)
        revision = 1
        if isinstance(record_json, Mapping) and isinstance(
            record_json.get("approval_revision"), int
        ):
            revision = int(record_json["approval_revision"])

        binding_json = row.get("binding_json")
        if isinstance(binding_json, str):
            binding_json = json.loads(binding_json)
        req_branch: str | None = None
        if isinstance(binding_json, Mapping):
            raw_branch = binding_json.get("branch_id")
            if isinstance(raw_branch, str) and raw_branch.strip():
                req_branch = raw_branch

        recorded = row["recorded_at"]
        if isinstance(recorded, datetime):
            decided_at = recorded.astimezone(UTC)
        else:
            decided_at = datetime.fromisoformat(
                str(recorded).replace("Z", "+00:00")
            ).astimezone(UTC)

        link = ApprovalAuditLink(
            approval_request_id=str(row["approval_request_id"]),
            approval_revision=revision,
            decision=str(row["decision"]),
            decided_by=str(row["actor_id"]),
            decided_at=decided_at,
            binding_digest="sha256:" + str(row["revision_binding_sha256"]),
            approval_record_ref=str(row["approval_record_id"]),
            world_id=str(row["world_id"]),
            action_id=binding.action_id,
        )
        return link, req_branch


def _parse_start_input(
    converter: Any, raw_payload: Any
) -> tuple[ActionBinding, WorkflowContext]:
    decoded = converter.from_payload(raw_payload)
    if not isinstance(decoded, Mapping):
        raise WorkflowHistoryError("Temporal start event payload must be a mapping")
    raw_binding = decoded.get("binding")
    raw_context = decoded.get("context")
    if not isinstance(raw_binding, Mapping) or not isinstance(raw_context, Mapping):
        raise WorkflowHistoryError(
            "Temporal start event lacks ActionBinding and WorkflowContext"
        )
    basis = tuple(
        StateRevision(
            entity_type=str(sr["entity_type"]),
            entity_id=str(sr["entity_id"]),
            revision=str(sr["revision"]),
        )
        for sr in cast("list[Mapping[str, Any]]", raw_binding["state_basis"])
    )
    binding = ActionBinding(
        action_id=str(raw_binding["action_id"]),
        world_id=str(raw_binding["world_id"]),
        environment_id=str(raw_binding["environment_id"]),
        proposal_id=str(raw_binding["proposal_id"]),
        proposal_revision=str(raw_binding["proposal_revision"]),
        plan_id=str(raw_binding["plan_id"]),
        plan_digest=str(raw_binding["plan_digest"]),
        plan_producer_id=str(raw_binding["plan_producer_id"]),
        command_type=str(raw_binding["command_type"]),
        command_version=int(raw_binding["command_version"]),
        target_type=str(raw_binding["target_type"]),
        target_id=str(raw_binding["target_id"]),
        command_digest=str(raw_binding["command_digest"]),
        state_basis=basis,
    )
    utc_raw = raw_context.get("utc_time")
    utc_time = (
        None
        if utc_raw is None
        else datetime.fromisoformat(str(utc_raw).replace("Z", "+00:00")).astimezone(UTC)
    )
    context = WorkflowContext(
        world_id=str(raw_context["world_id"]),
        correlation_id=str(raw_context["correlation_id"]),
        causation_id=cast("str | None", raw_context.get("causation_id")),
        trace_id=str(raw_context["trace_id"]),
        utc_time=utc_time,
        simulation_seconds=cast("float | None", raw_context.get("simulation_seconds")),
        simulation_run_id=cast("str | None", raw_context.get("simulation_run_id")),
        branch_id=cast("str | None", raw_context.get("branch_id")),
    )
    return binding, context


async def _fetch_run_provenance_from_history(
    handle: WorkflowHandle[Any, Any], converter: Any
) -> tuple[ActionBinding, WorkflowContext, list[datetime]]:
    start_payload: Any = None
    event_times: list[datetime] = []
    async for event in handle.fetch_history_events():
        if hasattr(event, "event_time") and event.event_time is not None:
            dt = event.event_time.ToDatetime()
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            event_times.append(dt.astimezone(UTC))
        if (
            event.event_type == EventType.EVENT_TYPE_WORKFLOW_EXECUTION_STARTED
            and start_payload is None
        ):
            payloads = event.workflow_execution_started_event_attributes.input.payloads
            if payloads:
                start_payload = payloads[0]
    if start_payload is None:
        raise WorkflowHistoryError(
            "Temporal workflow history contains no start input payload"
        )
    binding, context = _parse_start_input(converter, start_payload)
    return binding, context, event_times


class TemporalWorkflowHistoryProducer:
    """Rebuilds and persists domain workflow history directly from Temporal + HITL audit."""

    def __init__(
        self,
        *,
        client: Client,
        store: PostgresWorkflowHistoryStore,
        approval_lookup: ApprovalAuditLookup | None = None,
        clock: Any | None = None,
    ) -> None:
        self._client = client
        self._store = store
        self._approval_lookup = approval_lookup
        self._clock = clock or (lambda: datetime.now(UTC))

    async def sync_workflow_run(
        self,
        workflow_id: str,
        *,
        environment_id: str | None = None,
        world_id: str | None = None,
        action_id: str | None = None,
        run_id: str | None = None,
        approval_binding: ScheduleApprovalBindingV1 | None = None,
        approval_link_override: ApprovalAuditLink | None = None,
        rpc_timeout_seconds: float = 10.0,
    ) -> tuple[UpsertOutcome, WorkflowHistoryProjection]:
        from datetime import timedelta

        handle = self._client.get_workflow_handle(workflow_id, run_id=run_id)
        binding, context, history_times = await _fetch_run_provenance_from_history(
            handle, self._client.data_converter.payload_converter
        )
        if environment_id is not None and environment_id != binding.environment_id:
            raise WorkflowHistoryBindingError(
                "environment_id mismatch against start input"
            )
        if world_id is not None and world_id != binding.world_id:
            raise WorkflowHistoryBindingError("world_id mismatch against start input")
        if action_id is not None and action_id != binding.action_id:
            raise WorkflowHistoryBindingError("action_id mismatch against start input")

        timeout = timedelta(seconds=rpc_timeout_seconds)
        state_record: WorkflowStateRecord | None = await read_workflow_state(
            self._client,
            environment_id=binding.environment_id,
            world_id=binding.world_id,
            action_id=binding.action_id,
            clock=self._clock,
            timeout=timeout,
        )
        if state_record is None:
            raise WorkflowHistoryError(
                f"Temporal holds no active/retained state for workflow_id={workflow_id}"
            )
        if run_id is not None and state_record.run_id != run_id:
            raise WorkflowHistoryError(
                "Temporal run_id does not match requested run_id"
            )

        run_handle = self._client.get_workflow_handle(
            workflow_id, run_id=state_record.run_id
        )
        raw_transitions: list[dict[str, Any]] | None = None
        try:
            raw_transitions = await run_handle.query(
                TRANSITIONS_QUERY, rpc_timeout=timeout
            )
        except (WorkflowQueryFailedError, WorkflowQueryRejectedError, RPCError):
            raw_transitions = None

        timeline: list[WorkflowTimelineEntry] = []
        if raw_transitions:
            for item in raw_transitions:
                timeline.append(
                    WorkflowTimelineEntry(
                        sequence=int(item["sequence"]),
                        recorded_at=datetime.fromisoformat(
                            str(item["recorded_at"]).replace("Z", "+00:00")
                        ).astimezone(UTC),
                        state=str(item["state"]),
                        wait_reason=cast("str | None", item.get("wait_reason")),
                        actor_kind=str(item.get("actor_kind") or "TEMPORAL_WORKFLOW"),
                        summary=str(item["summary"]),
                        evidence_ref=cast("str | None", item.get("evidence_ref")),
                    )
                )
        elif state_record.lifecycle and history_times:
            # Fallback to Temporal engine history timestamps when worker query is unavailable.
            last_event_time = history_times[-1]
            for seq, step_raw in enumerate(state_record.lifecycle, start=1):
                st_part, _, wait_part = step_raw.partition(":")
                step_time = (
                    history_times[seq - 1]
                    if seq - 1 < len(history_times)
                    else last_event_time
                )
                timeline.append(
                    WorkflowTimelineEntry(
                        sequence=seq,
                        recorded_at=step_time,
                        state=st_part,
                        wait_reason=wait_part or None,
                        actor_kind="TEMPORAL_ENGINE_HISTORY",
                        summary=f"Temporal history recorded {step_raw}",
                        evidence_ref=None,
                    )
                )
        else:
            raise WorkflowHistoryError(
                "Temporal workflow run lacks deterministic transition timestamps"
            )

        lookup_link: ApprovalAuditLink | None = None
        req_branch: str | None = None
        if self._approval_lookup is not None:
            lookup_link, req_branch = self._approval_lookup.lookup(binding)
        approval_link = (
            approval_link_override
            if approval_link_override is not None
            else lookup_link
        )
        branch_id, branch_source = resolve_authoritative_branch_id(
            binding=binding,
            context=context,
            approval_binding=approval_binding,
            approval_request_branch_id=req_branch,
        )
        projection = build_workflow_history_projection(
            binding=binding,
            state_record=state_record,
            recorded_at=timeline[-1].recorded_at,
            timeline=tuple(timeline),
            approval_link=approval_link,
            branch_id=branch_id,
            branch_binding_source=branch_source,
        )
        return self._store.upsert_history(projection)

    async def sync_recent_runs(self, *, limit: int = 100) -> list[UpsertOutcome]:
        outcomes: list[UpsertOutcome] = []
        query = f'WorkflowType = "{WORKFLOW_NAME}"'
        async for info in self._client.list_workflows(query):
            if len(outcomes) >= limit:
                break
            try:
                outcome, projection = await self.sync_workflow_run(
                    info.id, run_id=info.run_id
                )
            except Exception as error:
                # Type only: error text can carry connection or payload detail.
                LOGGER.error(
                    "workflow history run sync failed",
                    extra={
                        "event_name": "automation.history_run_failed",
                        "error_code": "HISTORY_RUN_SYNC_FAILED",
                        "error_type": type(error).__name__,
                        "workflow_instance_id": info.id,
                        "attributes": {"run_id": info.run_id},
                    },
                )
                raise
            if outcome is not UpsertOutcome.DUPLICATE_NOOP:
                LOGGER.info(
                    "workflow history run synced",
                    extra={
                        "event_name": "automation.history_run_synced",
                        "correlation_id": projection.correlation_id,
                        "world_id": projection.world_id,
                        "simulation_run_id": projection.simulation_run_id,
                        "workflow_instance_id": projection.workflow_id,
                        "attributes": {
                            "run_id": projection.run_id,
                            "outcome": outcome.value,
                        },
                    },
                )
            outcomes.append(outcome)
        return outcomes


def build_input_binding_from_request(
    request: ProtectedActionInput,
) -> tuple[ActionBinding, WorkflowContext]:
    return request.binding, request.context


__all__ = [
    "ApprovalAuditLookup",
    "PostgresApprovalAuditLookup",
    "TemporalWorkflowHistoryProducer",
    "build_input_binding_from_request",
]
