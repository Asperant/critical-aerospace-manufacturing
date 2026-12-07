"""TEST-SEC-003-002: authorization denial at Core's real command boundary.

These checks exercise the available Core transition entrypoints against the
disposable PostgreSQL fixture. They do not prove HTTP identity binding or the
Automation policy gate.
"""

from __future__ import annotations

import psycopg
import pytest
from manufacturing_core.commands import PlaceLotOnHold, ReleaseMaterialHold
from manufacturing_core.enforcement import AuthorizationDenied
from manufacturing_core.transitions import CoreTransitionService
from psycopg.rows import DictRow

pytestmark = pytest.mark.integration


def _setup_lot(connection: psycopg.Connection[DictRow]) -> None:
    connection.execute(
        "INSERT INTO core.manufacturing_route(id, revision) VALUES ('R-SEC', 'route-r1')"
    )
    connection.execute(
        "INSERT INTO core.production_order(id, revision, route_id) "
        "VALUES ('O-SEC', 'o-r1', 'R-SEC')"
    )
    connection.execute(
        "INSERT INTO core.lot(id, revision, order_id) VALUES ('L-SEC', 'l-r1', 'O-SEC')"
    )
    connection.execute(
        "INSERT INTO core.lot_state(id, revision) VALUES ('L-SEC', 'l-r1')"
    )


def _hold_command() -> PlaceLotOnHold:
    return PlaceLotOnHold.model_validate(
        {
            "idempotency_key": "sec-hold-denied",
            "world_id": "primary",
            "correlation_id": "corr-sec-hold",
            "target": {"entity_type": "Lot", "entity_id": "L-SEC"},
            "expected": {"expected_revision": "l-r1"},
            "hold_reason": "inspection anomaly",
            "material_hold_id": "H-SEC",
        }
    )


def _release_command() -> ReleaseMaterialHold:
    return ReleaseMaterialHold.model_validate(
        {
            "idempotency_key": "sec-release-denied",
            "world_id": "primary",
            "correlation_id": "corr-sec-release",
            "target": {"entity_type": "Lot", "entity_id": "L-SEC"},
            "expected": {"expected_revision": "l-r1"},
            "hold_id": "H-SEC",
            "release_reason": "review complete",
        }
    )


def test_unauthorized_hold_creates_no_database_effects(
    connection: psycopg.Connection[DictRow],
) -> None:
    _setup_lot(connection)
    service = CoreTransitionService(connection)

    with pytest.raises(AuthorizationDenied):
        service.place_lot_on_hold(set(), _hold_command())

    assert (
        connection.execute(
            "SELECT 1 FROM core.command_outcome WHERE idempotency_key = %s",
            ("sec-hold-denied",),
        ).fetchone()
        is None
    )
    assert (
        connection.execute(
            "SELECT 1 FROM core.material_hold WHERE id = %s", ("H-SEC",)
        ).fetchone()
        is None
    )
    assert (
        connection.execute(
            "SELECT 1 FROM core.outbox WHERE event->>'event_type' = %s",
            ("production.lot-held",),
        ).fetchone()
        is None
    )
    revision = connection.execute(
        "SELECT revision FROM core.lot WHERE id = %s", ("L-SEC",)
    ).fetchone()
    assert revision is not None and revision["revision"] == "l-r1"


def test_unauthorized_release_preserves_active_hold_and_creates_no_effects(
    connection: psycopg.Connection[DictRow],
) -> None:
    _setup_lot(connection)
    service = CoreTransitionService(connection)
    accepted = service.place_lot_on_hold({"core.lot.place_hold"}, _hold_command())
    assert accepted.status.value == "ACCEPTED"
    before_outbox = connection.execute(
        "SELECT count(*) AS count FROM core.outbox"
    ).fetchone()
    assert before_outbox is not None

    with pytest.raises(AuthorizationDenied):
        service.release_material_hold(set(), _release_command())

    assert (
        connection.execute(
            "SELECT 1 FROM core.command_outcome WHERE idempotency_key = %s",
            ("sec-release-denied",),
        ).fetchone()
        is None
    )
    hold = connection.execute(
        "SELECT status, released_at FROM core.material_hold WHERE id = %s",
        ("H-SEC",),
    ).fetchone()
    assert hold is not None
    assert hold["status"] == "ACTIVE"
    assert hold["released_at"] is None
    after_outbox = connection.execute(
        "SELECT count(*) AS count FROM core.outbox"
    ).fetchone()
    assert after_outbox is not None
    assert after_outbox["count"] == before_outbox["count"]
