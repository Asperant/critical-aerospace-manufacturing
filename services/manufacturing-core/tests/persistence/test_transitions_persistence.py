from __future__ import annotations

import psycopg
import pytest
from manufacturing_core.commands import (
    DispatchLot,
    OutcomeStatus,
    PlaceLotOnHold,
    ReleaseMaterialHold,
)
from manufacturing_core.enforcement import AuthorizationDenied
from manufacturing_core.transitions import CoreTransitionService
from psycopg.rows import DictRow

pytestmark = pytest.mark.integration


def setup_lot(connection: psycopg.Connection[DictRow]) -> None:
    connection.execute(
        "INSERT INTO core.manufacturing_route(id, revision) VALUES ('R-1', 'route-r1')"
    )
    connection.execute(
        "INSERT INTO core.production_order(id, revision, route_id) VALUES ('O-1', 'o-r1', 'R-1')"
    )
    connection.execute(
        "INSERT INTO core.lot(id, revision, order_id) VALUES ('L-1', 'l-r1', 'O-1')"
    )
    connection.execute(
        "INSERT INTO core.lot_state(id, revision) VALUES ('L-1', 'l-r1')"
    )


def setup_second_lot(connection: psycopg.Connection[DictRow]) -> None:
    connection.execute(
        "INSERT INTO core.lot(id, revision, order_id) VALUES ('L-2', 'l-r1', 'O-1')"
    )
    connection.execute(
        "INSERT INTO core.lot_state(id, revision) VALUES ('L-2', 'l-r1')"
    )


def hold_command(key: str = "hold-1") -> PlaceLotOnHold:
    return PlaceLotOnHold.model_validate(
        {
            "idempotency_key": key,
            "world_id": "primary",
            "correlation_id": "corr-hold",
            "target": {"entity_type": "Lot", "entity_id": "L-1"},
            "expected": {"expected_revision": "l-r1"},
            "hold_reason": "inspection anomaly",
            "material_hold_id": "H-1",
        }
    )


def release_command(key: str = "release-1") -> ReleaseMaterialHold:
    return ReleaseMaterialHold.model_validate(
        {
            "idempotency_key": key,
            "world_id": "primary",
            "correlation_id": "corr-release",
            "target": {"entity_type": "Lot", "entity_id": "L-1"},
            "expected": {"expected_revision": "l-r1"},
            "hold_id": "H-1",
            "release_reason": "review complete",
        }
    )


def test_hold_release_is_atomic_retained_and_idempotent(
    connection: psycopg.Connection[DictRow],
) -> None:
    setup_lot(connection)
    service = CoreTransitionService(connection)
    permissions = {"core.lot.place_hold", "core.material.release_hold"}
    placed = service.place_lot_on_hold(permissions, hold_command())
    assert placed.status is OutcomeStatus.ACCEPTED
    duplicate = service.place_lot_on_hold(permissions, hold_command("hold-2"))
    assert duplicate.status is OutcomeStatus.REJECTED
    assert duplicate.error_code == "HOLD_ALREADY_ACTIVE"
    release = release_command()
    released = service.release_material_hold(permissions, release)
    assert released.status is OutcomeStatus.ACCEPTED
    retry = service.release_material_hold(permissions, release)
    assert retry == released
    row = connection.execute(
        "SELECT status, released_at, release_reason FROM core.material_hold WHERE id = 'H-1'"
    ).fetchone()
    assert row is not None
    assert row["status"] == "RELEASED"
    assert row["released_at"] is not None
    assert row["release_reason"] == "review complete"
    revision = connection.execute(
        "SELECT revision FROM core.lot WHERE id = 'L-1'"
    ).fetchone()
    assert revision is not None
    assert revision["revision"] == "l-r1"
    event = connection.execute(
        "SELECT event, publication_status, attempt_count FROM core.outbox "
        "WHERE event->>'event_type' = 'production.lot-held' "
        "AND event->'payload'->>'material_hold_id' = %s",
        ("H-1",),
    ).fetchone()
    assert event is not None
    assert event["event"]["event_type"] == "production.lot-held"
    assert event["event"]["schema_version"] == 2
    assert event["event"]["payload"]["material_hold_id"] == "H-1"
    assert event["event"]["payload"]["reason"] == "inspection anomaly"
    assert event["publication_status"] == "PENDING"
    assert event["attempt_count"] == 0


def test_outbox_constraint_failure_rolls_back_core_mutation(
    connection: psycopg.Connection[DictRow], monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_lot(connection)
    service = CoreTransitionService(connection)
    permissions = {"core.lot.place_hold"}
    first = service.place_lot_on_hold(permissions, hold_command())
    assert first.status is OutcomeStatus.ACCEPTED
    existing = connection.execute(
        "SELECT event_id FROM core.outbox WHERE event_type = 'production.lot-held'"
    ).fetchone()
    assert existing is not None
    setup_second_lot(connection)
    duplicate_event_id = existing["event_id"]
    monkeypatch.setattr(
        "manufacturing_core.transitions.new_event_id", lambda: duplicate_event_id
    )
    second_data = hold_command("hold-2").model_dump(mode="json")
    second_data.update(
        {
            "correlation_id": "corr-hold-2",
            "target": {"entity_type": "Lot", "entity_id": "L-2"},
            "material_hold_id": "H-2",
        }
    )
    second = PlaceLotOnHold.model_validate(second_data)
    with pytest.raises(psycopg.errors.UniqueViolation):
        service.place_lot_on_hold(permissions, second)
    assert (
        connection.execute(
            "SELECT 1 FROM core.material_hold WHERE id = 'H-2'"
        ).fetchone()
        is None
    )
    assert (
        connection.execute(
            "SELECT 1 FROM core.command_outcome WHERE idempotency_key = 'hold-2'"
        ).fetchone()
        is None
    )


def test_accepted_dispatch_persists_typed_outbox_event_atomically_and_idempotently(
    connection: psycopg.Connection[DictRow],
) -> None:
    setup_lot(connection)
    connection.execute(
        "UPDATE core.lot_state SET execution_state = 'QUEUED' WHERE id = 'L-1'"
    )
    command = DispatchLot.model_validate(
        {
            "idempotency_key": "dispatch-accepted-1",
            "world_id": "primary",
            "correlation_id": "corr-dispatch-accepted",
            "target": {"entity_type": "Lot", "entity_id": "L-1"},
            "expected": {"expected_revision": "l-r1"},
            "operation_id": "OP-1",
            "resource_id": "E-1",
        }
    )
    service = CoreTransitionService(connection)

    accepted = service.dispatch_lot(
        {"core.lot.dispatch"}, command, resource_available=True
    )
    assert accepted.status is OutcomeStatus.ACCEPTED
    assert (
        service.dispatch_lot({"core.lot.dispatch"}, command, resource_available=True)
        == accepted
    )

    state = connection.execute(
        "SELECT revision, execution_state FROM core.lot_state WHERE id = 'L-1'"
    ).fetchone()
    assert state is not None
    assert state["execution_state"] == "DISPATCHED"
    assert state["revision"] != "l-r1"
    event = connection.execute(
        "SELECT event, publication_status, attempt_count FROM core.outbox "
        "WHERE event->>'event_type' = 'production.lot-dispatch-authorized'"
    ).fetchone()
    assert event is not None
    assert event["event"]["schema_version"] == 1
    assert event["event"]["world_id"] == "primary"
    assert event["event"]["correlation_id"] == "corr-dispatch-accepted"
    assert event["event"]["causation_id"] == str(command.command_id)
    assert event["event"]["payload"]["dispatch_id"] == str(command.command_id)
    assert event["event"]["payload"]["aggregate_version"] == 1
    assert event["event"]["payload"]["lot_revision"] == state["revision"]
    assert event["publication_status"] == "PENDING"
    assert event["attempt_count"] == 0
    dispatch_event_count = connection.execute(
        "SELECT count(*) AS count FROM core.outbox "
        "WHERE event->>'event_type' = 'production.lot-dispatch-authorized'"
    ).fetchone()
    assert dispatch_event_count is not None
    assert dispatch_event_count["count"] == 1


def test_dispatch_outbox_constraint_failure_rolls_back_execution_and_outcome(
    connection: psycopg.Connection[DictRow], monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_lot(connection)
    setup_second_lot(connection)
    connection.execute(
        "UPDATE core.lot_state SET execution_state = 'QUEUED' WHERE id = 'L-2'"
    )
    service = CoreTransitionService(connection)
    held = service.place_lot_on_hold({"core.lot.place_hold"}, hold_command())
    assert held.status is OutcomeStatus.ACCEPTED
    existing = connection.execute(
        "SELECT event_id FROM core.outbox WHERE event_type = 'production.lot-held'"
    ).fetchone()
    assert existing is not None
    monkeypatch.setattr(
        "manufacturing_core.transitions.new_event_id", lambda: existing["event_id"]
    )
    command = DispatchLot.model_validate(
        {
            "idempotency_key": "dispatch-conflict-1",
            "world_id": "primary",
            "correlation_id": "corr-dispatch-conflict",
            "target": {"entity_type": "Lot", "entity_id": "L-2"},
            "expected": {"expected_revision": "l-r1"},
            "operation_id": "OP-2",
            "resource_id": "E-2",
        }
    )

    with pytest.raises(psycopg.errors.UniqueViolation):
        service.dispatch_lot({"core.lot.dispatch"}, command, resource_available=True)

    state = connection.execute(
        "SELECT revision, execution_state FROM core.lot_state WHERE id = 'L-2'"
    ).fetchone()
    assert state is not None
    assert state["revision"] == "l-r1"
    assert state["execution_state"] == "QUEUED"
    assert (
        connection.execute(
            "SELECT 1 FROM core.command_outcome "
            "WHERE idempotency_key = 'dispatch-conflict-1'"
        ).fetchone()
        is None
    )


def test_dispatch_rejects_timestamp_only_freshness_without_expected_revision(
    connection: psycopg.Connection[DictRow],
) -> None:
    setup_lot(connection)
    connection.execute(
        "UPDATE core.lot_state SET execution_state = 'QUEUED' WHERE id = 'L-1'"
    )
    command = DispatchLot.model_validate(
        {
            "idempotency_key": "dispatch-no-revision-1",
            "world_id": "primary",
            "correlation_id": "corr-dispatch-no-revision",
            "target": {"entity_type": "Lot", "entity_id": "L-1"},
            "expected": {"observed_at": "2026-12-10T00:00:00Z"},
            "operation_id": "OP-1",
            "resource_id": "E-1",
        }
    )

    outcome = CoreTransitionService(connection).dispatch_lot(
        {"core.lot.dispatch"}, command, resource_available=True
    )

    assert outcome.status is OutcomeStatus.REJECTED
    assert outcome.error_code == "EXPECTED_REVISION_REQUIRED"
    state = connection.execute(
        "SELECT revision, execution_state FROM core.lot_state WHERE id = 'L-1'"
    ).fetchone()
    assert state is not None
    assert state["revision"] == "l-r1"
    assert state["execution_state"] == "QUEUED"
    assert (
        connection.execute(
            "SELECT 1 FROM core.outbox "
            "WHERE event->>'event_type' = 'production.lot-dispatch-authorized'"
        ).fetchone()
        is None
    )


def test_hold_dispatch_and_authorization_negative_paths(
    connection: psycopg.Connection[DictRow],
) -> None:
    setup_lot(connection)
    service = CoreTransitionService(connection)
    command = hold_command()
    with pytest.raises(AuthorizationDenied):
        service.place_lot_on_hold(set(), command)
    accepted = service.place_lot_on_hold({"core.lot.place_hold"}, command)
    assert accepted.status is OutcomeStatus.ACCEPTED
    dispatch = DispatchLot.model_validate(
        {
            "idempotency_key": "dispatch-1",
            "world_id": "primary",
            "correlation_id": "corr-dispatch",
            "target": {"entity_type": "Lot", "entity_id": "L-1"},
            "expected": {"expected_revision": "l-r1"},
            "operation_id": "OP-1",
            "resource_id": "E-1",
        }
    )
    # The active material hold is the primary dispatch safety gate, even when
    # the execution state is not yet QUEUED.
    outcome = service.dispatch_lot(
        {"core.lot.dispatch"}, dispatch, resource_available=True
    )
    assert outcome.status is OutcomeStatus.REJECTED
    assert outcome.error_code == "ACTIVE_HOLD"
    replay = service.dispatch_lot(
        {"core.lot.dispatch"}, dispatch, resource_available=True
    )
    assert replay == outcome
