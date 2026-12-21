from __future__ import annotations

from contextlib import nullcontext
from typing import Any, cast

import pytest
from cap_event_consumer.outbox import EventOutbox


class FakeConnection:
    def __init__(self, row: dict[str, object] | None) -> None:
        self.row = row
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def transaction(self) -> Any:
        return nullcontext()

    def execute(
        self, statement: object, params: tuple[object, ...] = ()
    ) -> FakeConnection:
        self.calls.append((str(statement), params))
        return self

    def fetchone(self) -> dict[str, object] | None:
        return self.row


def test_read_event_uses_a_read_only_exact_event_lookup() -> None:
    row = {
        "event_id": "observation-1",
        "subject": "vision.inspection-observation.v1",
        "payload": {"payload": {"observation_id": "observation-1"}},
    }
    connection = FakeConnection(row)
    actual = EventOutbox("vision", "inspection_observation_outbox").read_event(
        cast(Any, lambda: connection), event_id="observation-1"
    )
    assert actual == row
    assert connection.calls[0] == ("SET TRANSACTION READ ONLY", ())
    assert connection.calls[1][1] == ("observation-1",)


def test_read_event_returns_missing_without_claiming_or_mutating() -> None:
    connection = FakeConnection(None)
    assert (
        EventOutbox("vision", "inspection_observation_outbox").read_event(
            cast(Any, lambda: connection), event_id="missing"
        )
        is None
    )
    assert len(connection.calls) == 2
    assert all("UPDATE" not in str(statement) for statement, _ in connection.calls)


def test_read_event_rejects_blank_identity() -> None:
    with pytest.raises(ValueError, match="event ID is required"):
        EventOutbox("vision", "inspection_observation_outbox").read_event(
            cast(Any, lambda: FakeConnection(None)), event_id="  "
        )
