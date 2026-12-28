"""Core schedule activation transaction and restart persistence tests."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from conftest import Database
from manufacturing_core.database import connect_runtime
from manufacturing_core.schedule_activation import ActiveScheduleFact
from manufacturing_core.schedule_activation_repository import (
    ScheduleActivationRepository,
)

pytestmark = pytest.mark.integration


def fact(*, schedule_id: str = "TEST-SCHEDULE-1") -> ActiveScheduleFact:
    return ActiveScheduleFact(
        world_id="TEST-PRIMARY-WORLD",
        schedule_id=schedule_id,
        schedule_revision="schedule-r1",
        proposal_id="proposal-1",
        run_id="run-1",
        branch_id="PRIMARY",
        source_revision="source-r1",
        source_digest="sha256:" + "a" * 64,
        validator_evidence_id="validation-1",
        validator_evidence_digest="sha256:" + "b" * 64,
        approval_id="approval-1",
        approver_id="human-1",
        policy_revision="policy-r1",
        activated_at=datetime(2026, 12, 18, tzinfo=UTC),
    )


def test_activation_is_durable_and_source_change_invalidates_with_outbox(
    database: Database,
) -> None:
    activation_id = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    with connect_runtime(database.runtime_dsn) as connection:
        repository = ScheduleActivationRepository(connection)
        with connection.transaction():
            assert repository.activate(
                activation_id,
                "test-schedule-activation-key-1",
                fact(),
                correlation_id="test-schedule-activation",
                created_at=datetime(2026, 12, 18, tzinfo=UTC),
            )
        with connection.transaction():
            assert not repository.activate(
                activation_id,
                "test-schedule-activation-key-1",
                fact(),
                correlation_id="test-schedule-activation",
                created_at=datetime(2026, 12, 18, tzinfo=UTC),
            )
            current = repository.current("TEST-PRIMARY-WORLD")
            assert current is not None and current["status"] == "ACTIVE"
        with connection.transaction():
            assert (
                repository.current_for_source(
                    "TEST-PRIMARY-WORLD",
                    current_source_revision="source-r2",
                    correlation_id="test-schedule-invalidation",
                    now=datetime(2026, 12, 18, 0, 1, tzinfo=UTC),
                )
                is None
            )
            current = repository.current("TEST-PRIMARY-WORLD")
            assert current is not None and current["status"] == "INVALIDATED"
            assert current["current_source_revision"] == "source-r2"
            events = connection.execute(
                "SELECT event->>'event_type' AS event_type FROM core.outbox "
                "WHERE event->>'world_id'=%s ORDER BY created_at, outbox_id",
                ("TEST-PRIMARY-WORLD",),
            ).fetchall()
            assert [row["event_type"] for row in events] == [
                "planning.schedule-activated",
                "planning.schedule-invalidated",
            ]


def test_reused_activation_id_with_different_schedule_is_rejected(
    database: Database,
) -> None:
    activation_id = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    with connect_runtime(database.runtime_dsn) as connection:
        repository = ScheduleActivationRepository(connection)
        with connection.transaction():
            repository.activate(
                activation_id,
                "test-schedule-activation-key-2",
                fact(),
                correlation_id="test-schedule-activation-conflict",
                created_at=datetime(2026, 12, 18, tzinfo=UTC),
            )
        with (
            connection.transaction(),
            pytest.raises(ValueError, match="ACTIVATION_ID_REUSED"),
        ):
            repository.activate(
                activation_id,
                "test-schedule-activation-key-2",
                fact(schedule_id="TEST-SCHEDULE-OTHER"),
                correlation_id="test-schedule-activation-conflict",
                created_at=datetime(2026, 12, 18, tzinfo=UTC),
            )


def test_reused_idempotency_key_with_new_command_is_rejected(
    database: Database,
) -> None:
    with connect_runtime(database.runtime_dsn) as connection:
        repository = ScheduleActivationRepository(connection)
        with connection.transaction():
            repository.activate(
                UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc"),
                "shared-schedule-activation-key",
                fact(schedule_id="TEST-SCHEDULE-IDEM-1"),
                correlation_id="test-schedule-idempotency",
                created_at=datetime(2026, 12, 18, tzinfo=UTC),
            )
        with (
            connection.transaction(),
            pytest.raises(ValueError, match="IDEMPOTENCY_KEY_REUSED"),
        ):
            repository.activate(
                UUID("dddddddd-dddd-4ddd-8ddd-dddddddddddd"),
                "shared-schedule-activation-key",
                fact(schedule_id="TEST-SCHEDULE-IDEM-2"),
                correlation_id="test-schedule-idempotency",
                created_at=datetime(2026, 12, 18, tzinfo=UTC),
            )
