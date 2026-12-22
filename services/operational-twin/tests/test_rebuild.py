from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import nullcontext
from typing import Any

import pytest
from operational_twin.projector import ApplyResult, ProjectionState, Projector
from operational_twin.rebuild import TwinRebuildError, TwinRebuildJob


class _Connection:
    def __init__(self):
        self.autocommit = False
        self.calls = []
        self.closed = False

    def execute(self, sql, params):
        self.calls.append((sql, params))

    def transaction(self):
        return nullcontext()

    def close(self):
        self.closed = True


class _Store:
    consumer_scope = "twin-rebuild-test"

    def __init__(self, checkpoint=None):
        self.checkpoint = checkpoint
        self.calls = []

    def begin_rebuild(
        self, _connection: Any, *, world_id: str, branch_id: str, full: bool
    ) -> str | None:
        self.calls.append(("begin", world_id, branch_id, full))
        return None if full else self.checkpoint

    def restore_projector(
        self, _connection: Any, *, world_id: str, branch_id: str
    ) -> Projector:
        return Projector(ProjectionState(world_id, branch_id))

    def apply(
        self,
        _connection: Any,
        _projector: Projector,
        event: Any,
        *,
        keep_stale: bool,
    ) -> ApplyResult:
        self.calls.append(("apply", event.event_id, keep_stale))
        return ApplyResult("PROCESSED", event.event_id, event.event_id, "STALE")

    def finish_rebuild(
        self, _connection: Any, *, world_id: str, branch_id: str
    ) -> None:
        self.calls.append(("finish", world_id, branch_id))


class _Source:
    def __init__(self, pages):
        self._pages = pages
        self.calls = []

    def pages(self, **kwargs: Any) -> Iterator[Mapping[str, Any]]:
        self.calls.append(kwargs)
        yield from self._pages


def _event(event_id="event-1", version=1):
    return {
        "event_id": event_id,
        "producer": "manufacturing-core",
        "world_id": "world-a",
        "correlation_id": "incident-a",
        "causation_id": None,
        "trace_id": "trace-a",
        "event_type": "production.lot-held",
        "schema_version": 1,
        "occurred_at": {"clock": "UTC", "value": "2026-12-22T12:00:00Z"},
        "observed_at": "2026-12-22T12:00:00Z",
        "entity_refs": [
            {"entity_type": "Lot", "id": "lot-a", "revision": f"r{version}"}
        ],
        "payload": {
            "event_type": "production.lot-held",
            "schema_version": 1,
            "aggregate_type": "Lot",
            "aggregate_id": "lot-a",
            "aggregate_version": version,
            "lot_id": "lot-a",
            "lot_revision": f"r{version}",
            "material_hold_id": "hold-a",
            "reason": "test",
        },
    }


def test_full_rebuild_applies_pages_and_finishes_exact_scope():
    connection = _Connection()
    store = _Store()
    source = _Source(
        [
            {
                "records": [{"event": _event()}],
                "has_more": False,
                "replay_boundary": {
                    "created_at": "2026-12-22T12:00:00Z",
                    "outbox_id": "outbox-1",
                },
            }
        ]
    )

    report = TwinRebuildJob(connect=lambda: connection, store=store, source=source).run(
        mode="FULL",
        world_id="world-a",
        simulation_run_id="run-a",
        branch_id="branch-a",
        page_size=1,
    )

    assert report.events_seen == report.events_applied == 1
    assert report.final_event_id == "event-1"
    assert store.calls == [
        ("begin", "world-a", "branch-a", True),
        ("apply", "event-1", True),
        ("finish", "world-a", "branch-a"),
    ]
    assert source.calls[0]["after_event_id"] is None
    assert connection.calls[0][0].startswith("SELECT pg_advisory_lock")
    assert connection.calls[-1][0].startswith("SELECT pg_advisory_unlock")
    assert connection.closed


def test_partial_replay_begins_after_exact_checkpoint():
    connection = _Connection()
    store = _Store(checkpoint="event-0")
    source = _Source(
        [
            {
                "records": [{"event": _event("event-1")}],
                "has_more": False,
                "replay_boundary": None,
            }
        ]
    )

    report = TwinRebuildJob(connect=lambda: connection, store=store, source=source).run(
        mode="PARTIAL",
        world_id="world-a",
        simulation_run_id="run-a",
        branch_id="branch-a",
    )

    assert report.checkpoint_event_id == "event-0"
    assert source.calls[0]["after_event_id"] == "event-0"
    assert store.calls[0] == ("begin", "world-a", "branch-a", False)


def test_partial_replay_without_checkpoint_fails_closed():
    connection = _Connection()
    store = _Store(checkpoint=None)
    source = _Source([])
    with pytest.raises(TwinRebuildError, match="CHECKPOINT_REQUIRED"):
        TwinRebuildJob(connect=lambda: connection, store=store, source=source).run(
            mode="PARTIAL",
            world_id="world-a",
            simulation_run_id="run-a",
            branch_id="branch-a",
        )
    assert store.calls == [("begin", "world-a", "branch-a", False)]
    assert source.calls == []
    assert connection.closed
