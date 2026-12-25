"""WP-EVT-004: `twin-dead-letters` operator CLI (no payload bytes are printed)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from cap_demo_runtime import twin_dead_letters
from cap_event_consumer.ledger import Outcome


class _Connection:
    def __enter__(self) -> _Connection:
        return self

    def __exit__(self, *_: object) -> None:
        return None


@pytest.fixture(autouse=True)
def settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://twin@localhost/cap")
    monkeypatch.setattr(
        twin_dead_letters.psycopg.Connection, "connect", lambda *a, **k: _Connection()
    )


def test_list_prints_open_entries_without_payload(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    entry = {
        "dead_letter_id": 4,
        "event_id": None,
        "failure_type": "POISON",
        "first_failed_at": datetime(2026, 12, 25, tzinfo=UTC),
    }
    monkeypatch.setattr(
        twin_dead_letters.DeadLetterQueue, "open_entries", lambda *a: [entry]
    )
    assert twin_dead_letters.main(["list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == [{**entry, "first_failed_at": "2026-12-25T00:00:00+00:00"}]
    assert "payload" not in out[0]


def test_failed_redrive_reports_quarantined_and_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Broken:
        dead_letters: Any = None

        def redrive(self, *_: object, **__: object) -> Outcome:
            raise ValueError("world_id: scope mismatch")

    monkeypatch.setattr(twin_dead_letters, "build_consumer", lambda **_: Broken())
    assert twin_dead_letters.main(["redrive", "7", "--initiator", "op"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "dead_letter_id": 7,
        "status": "QUARANTINED",
        "error": "ValueError: world_id: scope mismatch",
    }


def test_redrive_requires_an_initiator() -> None:
    with pytest.raises(SystemExit):
        twin_dead_letters.main(["redrive", "7"])
