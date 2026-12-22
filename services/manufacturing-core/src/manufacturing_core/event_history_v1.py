"""Authenticated Core-owned retained event history for deterministic rebuild."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACT_VERSION = "core.event-history.v1"
OPERATION_ID = "getCoreEventHistoryV1"
OPERATION_VERSION = 1
READ_SCOPE = "core:event-history:read"
ROUTE_PATH = "/internal/v1/worlds/{world_id}/event-history/query"
MAX_PAGE_SIZE = 250


class EventHistoryError(ValueError):
    """Stable rejection or unavailable-source code for the read operation."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class EventHistoryKeyV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    created_at: datetime
    outbox_id: str = Field(min_length=1, pattern=r"^\S+$")

    @model_validator(mode="after")
    def utc_timestamp(self) -> Self:
        if (
            self.created_at.utcoffset() is None
            or self.created_at.utcoffset().total_seconds() != 0
        ):
            raise ValueError("created_at must be UTC")
        return self


class EventHistoryCursorV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str = Field(min_length=1, pattern=r"^\S+$")
    simulation_run_id: str = Field(min_length=1, pattern=r"^\S+$")
    branch_id: str = Field(min_length=1, pattern=r"^\S+$")
    after: EventHistoryKeyV1
    replay_boundary: EventHistoryKeyV1


class EventHistoryRequestV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["core.event-history.v1"]
    world_id: str = Field(min_length=1, pattern=r"^\S+$")
    simulation_run_id: str = Field(min_length=1, pattern=r"^\S+$")
    branch_id: str = Field(min_length=1, pattern=r"^\S+$")
    limit: int = Field(ge=1, le=MAX_PAGE_SIZE)
    after_event_id: str | None = Field(default=None, min_length=1, pattern=r"^\S+$")
    cursor: EventHistoryCursorV1 | None = None

    @model_validator(mode="after")
    def first_page_checkpoint_only(self) -> Self:
        if self.cursor is not None and self.after_event_id is not None:
            raise ValueError("after_event_id is valid only on the first page")
        return self


class EventHistoryTrustedContextV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    service_identity: str
    authorized_scopes: frozenset[str]


def validate_event_history_context(
    request: EventHistoryRequestV1,
    *,
    path_world_id: str,
    configured_world_id: str,
    context: EventHistoryTrustedContextV1,
) -> None:
    """Bind the query to the authenticated Twin principal and configured world."""
    if request.contract_version != CONTRACT_VERSION:
        raise EventHistoryError("CONTRACT_VERSION_MISMATCH")
    if context.service_identity != "cap-twin":
        raise EventHistoryError("AUTHENTICATED_SERVICE_REQUIRED")
    if context.authorized_scopes != frozenset({READ_SCOPE}):
        raise EventHistoryError("EXACT_READ_SCOPE_REQUIRED")
    if path_world_id != request.world_id or request.world_id != configured_world_id:
        raise EventHistoryError("WORLD_SCOPE_MISMATCH")
    cursor = request.cursor
    if cursor is not None:
        if (
            cursor.world_id != request.world_id
            or cursor.simulation_run_id != request.simulation_run_id
            or cursor.branch_id != request.branch_id
        ):
            raise EventHistoryError("CURSOR_SCOPE_MISMATCH")
        if (cursor.after.created_at, cursor.after.outbox_id) > (
            cursor.replay_boundary.created_at,
            cursor.replay_boundary.outbox_id,
        ):
            raise EventHistoryError("CURSOR_AFTER_REPLAY_BOUNDARY")


class EventHistoryQueryV1:
    """Read one deterministic page from Core's retained immutable outbox."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    @staticmethod
    def _scope_sql() -> str:
        # Older canonical events are world-scoped. Events which carry run or
        # branch identity are included only in their exact requested scope.
        return (
            "(COALESCE(event->>'simulation_run_id', "
            "event->'payload'->>'simulation_run_id', event->'payload'->>'run_id') "
            "IS NULL OR COALESCE(event->>'simulation_run_id', "
            "event->'payload'->>'simulation_run_id', event->'payload'->>'run_id') = %s) "
            "AND (COALESCE(event->>'branch_id', event->'payload'->>'branch_id') "
            "IS NULL OR COALESCE(event->>'branch_id', event->'payload'->>'branch_id') = %s)"
        )

    def read(self, request: EventHistoryRequestV1) -> dict[str, object]:
        scope_sql = self._scope_sql()
        if request.cursor is None:
            after = None
            if request.after_event_id is not None:
                after_row = self._connection.execute(
                    "SELECT created_at, outbox_id FROM core.outbox "
                    "WHERE world_id = %s AND event_id = %s AND "
                    + scope_sql
                    + " LIMIT 1",
                    (
                        request.world_id,
                        request.after_event_id,
                        request.simulation_run_id,
                        request.branch_id,
                    ),
                ).fetchone()
                if after_row is None:
                    raise EventHistoryError("REPLAY_START_NOT_FOUND")
                after = EventHistoryKeyV1.model_validate(after_row)
            boundary_row = self._connection.execute(
                "SELECT created_at, outbox_id FROM core.outbox "
                "WHERE world_id = %s AND "
                + scope_sql
                + " ORDER BY created_at DESC, outbox_id DESC LIMIT 1",
                (request.world_id, request.simulation_run_id, request.branch_id),
            ).fetchone()
            boundary = (
                None
                if boundary_row is None
                else EventHistoryKeyV1.model_validate(boundary_row)
            )
        else:
            boundary = request.cursor.replay_boundary
            after = request.cursor.after

        rows: list[Any] = []
        if boundary is not None:
            clauses = [
                "world_id = %s",
                scope_sql,
                "(created_at, outbox_id) <= (%s, %s)",
            ]
            params: list[object] = [
                request.world_id,
                request.simulation_run_id,
                request.branch_id,
                boundary.created_at,
                boundary.outbox_id,
            ]
            if after is not None:
                clauses.append("(created_at, outbox_id) > (%s, %s)")
                params.extend((after.created_at, after.outbox_id))
            params.append(request.limit + 1)
            rows = self._connection.execute(
                "SELECT outbox_id, created_at, event FROM core.outbox WHERE "
                + " AND ".join(f"({clause})" for clause in clauses)
                + " ORDER BY created_at, outbox_id LIMIT %s",
                tuple(params),
            ).fetchall()

        has_more = len(rows) > request.limit
        page_rows = rows[: request.limit]
        records: list[dict[str, object]] = []
        for row in page_rows:
            event = row["event"]
            if not isinstance(event, dict) or event.get("world_id") != request.world_id:
                raise EventHistoryError("RETAINED_EVENT_SCOPE_INVALID")
            records.append(
                {
                    "outbox_id": row["outbox_id"],
                    "created_at": row["created_at"]
                    .astimezone(UTC)
                    .isoformat()
                    .replace("+00:00", "Z"),
                    "event": event,
                }
            )

        next_cursor = None
        if has_more and boundary is not None and page_rows:
            last = page_rows[-1]
            next_cursor = EventHistoryCursorV1(
                world_id=request.world_id,
                simulation_run_id=request.simulation_run_id,
                branch_id=request.branch_id,
                after=EventHistoryKeyV1(
                    created_at=last["created_at"], outbox_id=last["outbox_id"]
                ),
                replay_boundary=boundary,
            ).model_dump(mode="json")

        result: dict[str, object] = {
            "contract_version": CONTRACT_VERSION,
            "world_id": request.world_id,
            "simulation_run_id": request.simulation_run_id,
            "branch_id": request.branch_id,
            "records": records,
            "has_more": has_more,
            "replay_boundary": (
                None if boundary is None else boundary.model_dump(mode="json")
            ),
        }
        if next_cursor is not None:
            result["next_cursor"] = next_cursor
        return result
