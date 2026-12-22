from datetime import UTC, datetime
from typing import Any, cast

import pytest
from manufacturing_core.event_history_v1 import (
    READ_SCOPE,
    EventHistoryCursorV1,
    EventHistoryError,
    EventHistoryKeyV1,
    EventHistoryQueryV1,
    EventHistoryRequestV1,
    EventHistoryTrustedContextV1,
    validate_event_history_context,
)
from pydantic import ValidationError

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def _request(
    *, cursor: EventHistoryCursorV1 | None = None, limit: int = 2
) -> EventHistoryRequestV1:
    return EventHistoryRequestV1(
        contract_version="core.event-history.v1",
        world_id="world-a",
        simulation_run_id="run-a",
        branch_id="branch-a",
        limit=limit,
        cursor=cursor,
    )


class _Connection:
    def __init__(self, boundary=None, rows=()):
        self.boundary = boundary
        self.rows = list(rows)
        self.calls = []

    def execute(self, sql, params):
        self.calls.append((sql, params))
        if "event_id = %s" in sql:
            return _Result(
                [
                    {
                        "created_at": NOW.replace(second=1),
                        "outbox_id": "outbox-1",
                    }
                ]
            )
        if sql.startswith("SELECT created_at, outbox_id"):
            return _Result(None if self.boundary is None else [self.boundary])
        return _Result(self.rows)


class _Result:
    def __init__(self, rows):
        self.rows = rows or []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


def _record(index, *, at=None, event=None):
    return {
        "outbox_id": f"outbox-{index}",
        "created_at": at or NOW.replace(second=index),
        "event": event
        or {
            "event_id": f"event-{index}",
            "event_type": "production.lot-held",
            "world_id": "world-a",
            "producer": "manufacturing-core",
            "correlation_id": "incident-a",
            "trace_id": "trace-a",
            "payload": {"aggregate_id": "lot-a", "aggregate_version": index},
        },
    }


def test_service_and_exact_scope_are_required():
    request = _request()
    context = EventHistoryTrustedContextV1(
        service_identity="cap-twin", authorized_scopes=frozenset({READ_SCOPE})
    )
    validate_event_history_context(
        request,
        path_world_id="world-a",
        configured_world_id="world-a",
        context=context,
    )
    with pytest.raises(EventHistoryError, match="AUTHENTICATED_SERVICE_REQUIRED"):
        validate_event_history_context(
            request,
            path_world_id="world-a",
            configured_world_id="world-a",
            context=context.model_copy(update={"service_identity": "cap-other"}),
        )
    with pytest.raises(EventHistoryError, match="EXACT_READ_SCOPE_REQUIRED"):
        validate_event_history_context(
            request,
            path_world_id="world-a",
            configured_world_id="world-a",
            context=context.model_copy(
                update={
                    "authorized_scopes": frozenset({READ_SCOPE, "core:lot:dispatch"})
                }
            ),
        )


def test_request_rejects_unbounded_or_zero_page_size():
    with pytest.raises(ValidationError):
        _request(limit=0)
    with pytest.raises(ValidationError):
        _request(limit=251)


def test_world_and_cursor_scope_are_bound_before_read():
    request = _request()
    context = EventHistoryTrustedContextV1(
        service_identity="cap-twin", authorized_scopes=frozenset({READ_SCOPE})
    )
    with pytest.raises(EventHistoryError, match="WORLD_SCOPE_MISMATCH"):
        validate_event_history_context(
            request,
            path_world_id="world-b",
            configured_world_id="world-a",
            context=context,
        )

    key = EventHistoryKeyV1(created_at=NOW, outbox_id="outbox-1")
    cursor = EventHistoryCursorV1(
        world_id="world-b",
        simulation_run_id="run-a",
        branch_id="branch-a",
        after=key,
        replay_boundary=key,
    )
    with pytest.raises(EventHistoryError, match="CURSOR_SCOPE_MISMATCH"):
        validate_event_history_context(
            _request(cursor=cursor),
            path_world_id="world-a",
            configured_world_id="world-a",
            context=context,
        )


def test_first_page_captures_boundary_and_preserves_original_event():
    boundary = {"created_at": NOW.replace(second=4), "outbox_id": "outbox-4"}
    event = _record(1)["event"]
    connection = _Connection(
        boundary=boundary,
        rows=[_record(1, event=event), _record(2), _record(3)],
    )

    page = cast(dict[str, Any], EventHistoryQueryV1(connection).read(_request()))

    assert [row["outbox_id"] for row in page["records"]] == [
        "outbox-1",
        "outbox-2",
    ]
    assert page["records"][0]["event"] == event
    assert page["records"][0]["event"]["event_id"] == "event-1"
    assert page["has_more"] is True
    assert page["replay_boundary"]["outbox_id"] == "outbox-4"
    assert page["next_cursor"]["after"]["outbox_id"] == "outbox-2"
    assert page["next_cursor"]["replay_boundary"]["outbox_id"] == "outbox-4"
    query_sql = connection.calls[-1][0]
    assert "world_id = %s" in query_sql
    assert "simulation_run_id" in query_sql
    assert "branch_id" in query_sql
    assert "ORDER BY created_at, outbox_id" in query_sql
    assert "(created_at, outbox_id) <= (%s, %s)" in query_sql


def test_continuation_uses_original_boundary_and_ends_without_new_cursor():
    key1 = EventHistoryKeyV1(created_at=NOW.replace(second=1), outbox_id="outbox-1")
    bound = EventHistoryKeyV1(created_at=NOW.replace(second=4), outbox_id="outbox-4")
    cursor = EventHistoryCursorV1(
        world_id="world-a",
        simulation_run_id="run-a",
        branch_id="branch-a",
        after=key1,
        replay_boundary=bound,
    )
    connection = _Connection(rows=[_record(2), _record(3)])

    page = cast(
        dict[str, Any], EventHistoryQueryV1(connection).read(_request(cursor=cursor))
    )

    assert [row["outbox_id"] for row in page["records"]] == [
        "outbox-2",
        "outbox-3",
    ]
    assert page["has_more"] is False
    assert "next_cursor" not in page
    assert page["replay_boundary"]["outbox_id"] == "outbox-4"
    assert connection.calls[0][1][3:5] == (bound.created_at, bound.outbox_id)
    assert connection.calls[0][1][5:7] == (key1.created_at, key1.outbox_id)


def test_empty_history_returns_empty_page_with_no_boundary():
    page = cast(dict[str, Any], EventHistoryQueryV1(_Connection()).read(_request()))

    assert page["records"] == []
    assert page["has_more"] is False
    assert page["replay_boundary"] is None


def test_partial_replay_starts_after_retained_event_identity():
    boundary = {"created_at": NOW.replace(second=4), "outbox_id": "outbox-4"}
    connection = _Connection(boundary=boundary, rows=[_record(2), _record(3)])
    request = _request()
    request = request.model_copy(update={"after_event_id": "event-1"})

    page = cast(dict[str, Any], EventHistoryQueryV1(connection).read(request))

    assert [row["outbox_id"] for row in page["records"]] == [
        "outbox-2",
        "outbox-3",
    ]
    assert connection.calls[0][1][1] == "event-1"
    assert "event_id = %s" in connection.calls[0][0]
    assert "(created_at, outbox_id) > (%s, %s)" in connection.calls[-1][0]


def test_partial_checkpoint_cannot_be_combined_with_a_continuation_cursor():
    key = EventHistoryKeyV1(created_at=NOW, outbox_id="outbox-1")
    cursor = EventHistoryCursorV1(
        world_id="world-a",
        simulation_run_id="run-a",
        branch_id="branch-a",
        after=key,
        replay_boundary=key,
    )
    with pytest.raises(ValidationError):
        EventHistoryRequestV1(
            contract_version="core.event-history.v1",
            world_id="world-a",
            simulation_run_id="run-a",
            branch_id="branch-a",
            limit=2,
            after_event_id="event-0",
            cursor=cursor,
        )
