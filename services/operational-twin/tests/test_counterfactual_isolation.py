"""WP-TWIN-005 real PostgreSQL isolation slices for five Twin worlds."""

from __future__ import annotations

from dataclasses import replace

import pytest
from operational_twin import (
    AdmissionError,
    PostgresProjectionStore,
    ProjectionEvent,
    ProjectionState,
    Projector,
)
from test_postgres_projection import (
    apply_event,
    connect_dict,
    event,
    restore,
)

pytest_plugins = ("test_postgres_projection",)
pytestmark = pytest.mark.integration


def _scoped_event(
    event_id: str,
    version: int,
    *,
    world_id: str,
    branch_id: str,
    epistemic_class: str,
) -> ProjectionEvent:
    item = event(
        event_id,
        version,
        world_id=world_id,
        branch_id=branch_id,
        aggregate_id="LOT-SHARED",
    )
    payload = dict(item.payload)
    payload["epistemic_class"] = epistemic_class
    return replace(item, payload=payload)


def test_five_world_projections_restore_without_cross_world_leakage(
    twin_database_dsn: str,
) -> None:
    worlds = (
        ("SHOP-2", "PRIMARY", (("E-LIVE", 1, "OBSERVED"),)),
        (
            "WHAT_IF-1",
            "FORK-1",
            (
                ("E-FORK-1-BASE", 1, "COUNTERFACTUAL"),
                ("E-FORK-1-ALT", 2, "COUNTERFACTUAL"),
            ),
        ),
        (
            "WHAT_IF-2",
            "FORK-2",
            (
                ("E-FORK-2-BASE", 1, "COUNTERFACTUAL"),
                ("E-FORK-2-ALT", 2, "COUNTERFACTUAL"),
            ),
        ),
        (
            "WHAT_IF-3",
            "FORK-3",
            (
                ("E-FORK-3-BASE", 1, "COUNTERFACTUAL"),
                ("E-FORK-3-ALT", 2, "COUNTERFACTUAL"),
            ),
        ),
        (
            "WHAT_IF-4",
            "FORK-4",
            (
                ("E-FORK-4-BASE", 1, "COUNTERFACTUAL"),
                ("E-FORK-4-ALT", 2, "COUNTERFACTUAL"),
            ),
        ),
    )
    store = PostgresProjectionStore("twin-test-five-worlds")

    for world_id, branch_id, world_events in worlds:
        projector = Projector(ProjectionState(world_id, branch_id))
        for event_id, version, epistemic_class in world_events:
            assert (
                apply_event(
                    twin_database_dsn,
                    store,
                    projector,
                    _scoped_event(
                        event_id,
                        version,
                        world_id=world_id,
                        branch_id=branch_id,
                        epistemic_class=epistemic_class,
                    ),
                )
                == "PROCESSED"
            )

    for world_id, branch_id, world_events in worlds:
        latest_event_id, latest_version, epistemic_class = world_events[-1]
        restored = restore(twin_database_dsn, store, world_id, branch_id)
        entity = restored.query("Lot", "LOT-SHARED")
        assert restored.state.world_id == world_id
        assert restored.state.branch_id == branch_id
        assert restored.state.applied_events == {
            event_id: version for event_id, version, _ in world_events
        }
        assert entity is not None
        assert entity["source_event_id"] == latest_event_id
        assert entity["hold_id"] == f"H-{latest_version}"
        assert entity["epistemic_class"] == epistemic_class


def test_cross_world_write_is_rejected_before_postgres_persistence(
    twin_database_dsn: str,
) -> None:
    store = PostgresProjectionStore("twin-test-cross-world-write")
    primary = Projector(ProjectionState("SHOP-2", "PRIMARY"))
    fork_event = _scoped_event(
        "E-CROSS-WORLD",
        1,
        world_id="WHAT_IF-1",
        branch_id="FORK-1",
        epistemic_class="COUNTERFACTUAL",
    )

    with pytest.raises(AdmissionError, match="event scope does not match projection"):
        apply_event(twin_database_dsn, store, primary, fork_event)

    with connect_dict(twin_database_dsn) as connection, connection.transaction():
        row = connection.execute(
            """
            SELECT count(*) AS event_count FROM twin.applied_event
            WHERE consumer_scope = %s AND event_id = %s
            """,
            (store.consumer_scope, fork_event.event_id),
        ).fetchone()
    assert row is not None and row["event_count"] == 0
