"""PostgreSQL durable store for WP-AUTO-006 workflow history projections."""

from __future__ import annotations

import json
from collections.abc import Mapping
from enum import StrEnum
from typing import Any, cast

from cap_event_consumer.database import connect_runtime

from automation.workflow_history import (
    WorkflowHistoryBindingError,
    WorkflowHistoryError,
    WorkflowHistoryProjection,
    _nonblank,
    validate_projection_transition,
    verify_projection_digests,
)


class UpsertOutcome(StrEnum):
    INSERTED = "INSERTED"
    UPDATED = "UPDATED"
    DUPLICATE_NOOP = "DUPLICATE_NOOP"


class PostgresWorkflowHistoryStore:
    """Durable, idempotent, conflict-checked PostgreSQL store over automation.workflow_history_projection."""

    def __init__(self, dsn: str) -> None:
        _nonblank(dsn, "CAP_AUTOMATION_HISTORY_DSN")
        self._dsn = dsn

    def check_health(self) -> None:
        with connect_runtime(
            self._dsn, application_name="automation-history-health"
        ) as connection:
            connection.execute("SELECT 1")

    def _row_to_projection(self, row: Mapping[str, Any]) -> WorkflowHistoryProjection:
        payload = row["projection_payload"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        if not isinstance(payload, Mapping):
            raise WorkflowHistoryError("stored projection_payload must be an object")
        return WorkflowHistoryProjection.from_v1_record(
            cast("Mapping[str, Any]", payload),
            branch_id=cast("str | None", row.get("branch_id")),
            branch_binding_source=cast("str | None", row.get("branch_binding_source")),
            v2_content_digest=cast("str | None", row.get("v2_content_digest")),
        )

    def upsert_history(
        self, projection: WorkflowHistoryProjection
    ) -> tuple[UpsertOutcome, WorkflowHistoryProjection]:
        verify_projection_digests(projection)
        payload_json = json.dumps(
            projection.to_record(),
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        approval_json = (
            None
            if projection.approval_link is None
            else json.dumps(
                projection.approval_link.to_record(),
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        )
        outcome_json = (
            None
            if projection.outcome is None
            else json.dumps(
                projection.outcome,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        )
        with (
            connect_runtime(
                self._dsn, application_name="automation-history-writer"
            ) as connection,
            connection.transaction(),
        ):
            row = connection.execute(
                """
                SELECT workflow_id, run_id, world_id, environment_id,
                       branch_id, branch_binding_source, simulation_run_id,
                       action_id, correlation_id, recorded_at, workflow_state,
                       wait_reason, engine_status, observation, end_reason,
                       approval_link, outcome, timeline_length,
                       content_digest, v2_content_digest, projection_payload
                FROM automation.workflow_history_projection
                WHERE workflow_id = %s AND run_id = %s
                FOR UPDATE
                """,
                (projection.workflow_id, projection.run_id),
            ).fetchone()
            if row is None:
                connection.execute(
                    """
                    INSERT INTO automation.workflow_history_projection (
                        workflow_id, run_id, world_id, environment_id,
                        branch_id, branch_binding_source, simulation_run_id,
                        action_id, correlation_id, recorded_at, workflow_state,
                        wait_reason, engine_status, observation, end_reason,
                        approval_link, outcome, timeline_length,
                        content_digest, v2_content_digest, projection_payload
                    ) VALUES (
                        %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s::jsonb, %s::jsonb, %s,
                        %s, %s, %s::jsonb
                    )
                    """,
                    (
                        projection.workflow_id,
                        projection.run_id,
                        projection.world_id,
                        projection.environment_id,
                        projection.branch_id,
                        projection.branch_binding_source,
                        projection.simulation_run_id,
                        projection.action_id,
                        projection.correlation_id,
                        projection.recorded_at,
                        projection.workflow_state,
                        projection.wait_reason,
                        projection.engine_status,
                        projection.observation,
                        projection.end_reason,
                        approval_json,
                        outcome_json,
                        len(projection.timeline),
                        projection.content_digest,
                        projection.v2_content_digest,
                        payload_json,
                    ),
                )
                return UpsertOutcome.INSERTED, projection

            existing = self._row_to_projection(row)
            if validate_projection_transition(existing, projection):
                return UpsertOutcome.DUPLICATE_NOOP, existing

            connection.execute(
                """
                UPDATE automation.workflow_history_projection
                SET branch_id = %s,
                    branch_binding_source = %s,
                    simulation_run_id = %s,
                    correlation_id = %s,
                    recorded_at = %s,
                    workflow_state = %s,
                    wait_reason = %s,
                    engine_status = %s,
                    observation = %s,
                    end_reason = %s,
                    approval_link = %s::jsonb,
                    outcome = %s::jsonb,
                    timeline_length = %s,
                    content_digest = %s,
                    v2_content_digest = %s,
                    projection_payload = %s::jsonb,
                    updated_at = transaction_timestamp()
                WHERE workflow_id = %s AND run_id = %s
                """,
                (
                    projection.branch_id,
                    projection.branch_binding_source,
                    projection.simulation_run_id,
                    projection.correlation_id,
                    projection.recorded_at,
                    projection.workflow_state,
                    projection.wait_reason,
                    projection.engine_status,
                    projection.observation,
                    projection.end_reason,
                    approval_json,
                    outcome_json,
                    len(projection.timeline),
                    projection.content_digest,
                    projection.v2_content_digest,
                    payload_json,
                    projection.workflow_id,
                    projection.run_id,
                ),
            )
            return UpsertOutcome.UPDATED, projection

    def record_history(
        self, projection: WorkflowHistoryProjection
    ) -> WorkflowHistoryProjection:
        _, stored = self.upsert_history(projection)
        return stored

    def get(self, workflow_id: str, run_id: str) -> WorkflowHistoryProjection | None:
        _nonblank(workflow_id, "workflow_id")
        _nonblank(run_id, "run_id")
        with connect_runtime(
            self._dsn, application_name="automation-history-reader"
        ) as connection:
            row = connection.execute(
                """
                SELECT workflow_id, run_id, world_id, environment_id,
                       branch_id, branch_binding_source, simulation_run_id,
                       action_id, correlation_id, recorded_at, workflow_state,
                       wait_reason, engine_status, observation, end_reason,
                       approval_link, outcome, timeline_length,
                       content_digest, v2_content_digest, projection_payload
                FROM automation.workflow_history_projection
                WHERE workflow_id = %s AND run_id = %s
                """,
                (workflow_id, run_id),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_projection(row)

    def query(
        self,
        *,
        world_id: str,
        correlation_id: str | None = None,
        action_id: str | None = None,
        simulation_run_id: str | None = None,
        branch_id: str | None = None,
        require_branch: bool = False,
        limit: int = 50,
    ) -> tuple[WorkflowHistoryProjection, ...]:
        _nonblank(world_id, "world_id")
        if require_branch and (not isinstance(branch_id, str) or not branch_id.strip()):
            raise WorkflowHistoryBindingError("branch_id is required")
        with connect_runtime(
            self._dsn, application_name="automation-history-reader"
        ) as connection:
            rows = connection.execute(
                """
                SELECT workflow_id, run_id, world_id, environment_id,
                       branch_id, branch_binding_source, simulation_run_id,
                       action_id, correlation_id, recorded_at, workflow_state,
                       wait_reason, engine_status, observation, end_reason,
                       approval_link, outcome, timeline_length,
                       content_digest, v2_content_digest, projection_payload
                FROM automation.workflow_history_projection
                WHERE world_id = %s
                  AND (%s::text IS NULL OR correlation_id = %s)
                  AND (%s::text IS NULL OR action_id = %s)
                  AND (%s::text IS NULL OR simulation_run_id = %s)
                  AND (
                      (NOT %s AND %s::text IS NULL)
                      OR (branch_id IS NOT NULL AND branch_id = %s)
                  )
                ORDER BY recorded_at DESC, workflow_id DESC, run_id DESC
                LIMIT %s
                """,
                (
                    world_id,
                    correlation_id,
                    correlation_id,
                    action_id,
                    action_id,
                    simulation_run_id,
                    simulation_run_id,
                    require_branch,
                    branch_id,
                    branch_id,
                    limit,
                ),
            ).fetchall()
        return tuple(self._row_to_projection(row) for row in rows)


__all__ = ["PostgresWorkflowHistoryStore", "UpsertOutcome"]
