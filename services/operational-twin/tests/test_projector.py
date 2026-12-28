from __future__ import annotations

from pathlib import Path

import pytest
from operational_twin import (
    ProjectionEvent,
    ProjectionGap,
    ProjectionOrderError,
    ProjectionState,
    Projector,
)
from operational_twin.nats_consumer import apply_delivery, consumer_configuration


def event(
    event_id: str,
    version: int,
    event_type: str = "production.lot-held",
    *,
    world: str = "PRIMARY",
    branch: str = "PRIMARY",
    aggregate_id: str = "LOT-1",
) -> ProjectionEvent:
    return ProjectionEvent(
        event_id,
        event_type,
        world,
        "Lot",
        aggregate_id,
        version,
        {
            "event_type": event_type,
            "aggregate_type": "Lot",
            "aggregate_id": aggregate_id,
            "aggregate_version": version,
            "material_hold_id": "H-1",
            "reason": "quality",
        },
        branch,
    )


def test_production_projection_is_traceable_and_read_only() -> None:
    projector = Projector(ProjectionState("PRIMARY"))
    result = projector.apply(event("E-1", 1))
    assert result.outcome == "PROCESSED"
    query = projector.query("Lot", "LOT-1")
    assert query is not None
    assert query["source_event_id"] == "E-1"
    assert projector.health()["source_revision"] == "E-1"
    assert query["epistemic_class"] == "OBSERVED"
    assert query["freshness"] == "FRESH"
    assert "lifecycle" not in query
    assert "execution_state" not in query
    assert not hasattr(projector, "mutate")


def test_lot_held_event_preserves_independent_lifecycle_and_execution_state() -> None:
    state = ProjectionState("PRIMARY")
    state.entities[("Lot", "LOT-1")] = {
        "lifecycle": "IN_PRODUCTION",
        "execution_state": "DISPATCHED",
    }
    projector = Projector(state)

    projector.apply(event("E-1", 1))

    projected = projector.query("Lot", "LOT-1")
    assert projected is not None
    assert projected["lifecycle"] == "IN_PRODUCTION"
    assert projected["execution_state"] == "DISPATCHED"
    assert projected["hold_id"] == "H-1"


@pytest.mark.parametrize(
    "fixture_name", ("lot-held.twin.json", "lot-held.v2.twin.json")
)
def test_registered_core_lot_held_versions_preserve_source_revision(
    fixture_name: str,
) -> None:
    import json

    fixture_path = (
        Path(__file__).parents[2] / f"manufacturing-core/contracts/v1/{fixture_name}"
    )
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))
    event_id = "CORE-EVENT-7"
    wire = {
        "envelope": {
            "event_id": event_id,
            "event_type": payload["event_type"],
            "schema_version": 1,
            "producer": "manufacturing-core",
            "world_id": "PRIMARY",
            "correlation_id": "CORR-7",
            "causation_id": None,
            "trace_id": "TRACE-7",
            "occurred_at": {"clock": "UTC", "value": "2026-01-01T00:00:00Z"},
            "observed_at": "2026-01-01T00:00:01Z",
            "entity_refs": [
                {
                    "entity_type": payload["aggregate_type"],
                    "id": payload["aggregate_id"],
                    "revision": payload["lot_revision"],
                }
            ],
        },
        "payload": payload,
    }
    state = ProjectionState("PRIMARY")
    state.aggregate_revisions[("Lot", payload["aggregate_id"])] = (
        payload["aggregate_version"] - 1
    )
    projector = Projector(state)

    result = apply_delivery(
        projector,
        json.dumps(wire).encode(),
        expected_world_id="PRIMARY",
    )

    assert result.outcome == "PROCESSED"
    projected = projector.query("Lot", payload["aggregate_id"])
    assert projected is not None
    assert "lifecycle" not in projected
    assert "execution_state" not in projected
    assert projected["hold_id"] == payload["material_hold_id"]
    assert projected["source_event_id"] == event_id
    assert projected["source_revision"] == payload["lot_revision"]


def test_duplicate_is_idempotent() -> None:
    projector = Projector(ProjectionState("PRIMARY"))
    projector.apply(event("E-1", 1))
    assert projector.apply(event("E-1", 1)).outcome == "DUPLICATE"
    assert len(projector.state.entities) == 1


def test_release_clears_only_the_matching_hold_dimension() -> None:
    projector = Projector(ProjectionState("PRIMARY"))
    projector.apply(event("E-1", 1))
    current = projector.state.entities[("Lot", "LOT-1")]
    current.update(lifecycle_state="IN_PRODUCTION", execution_state="PROCESSING")

    release = ProjectionEvent(
        "E-2",
        "production.material-hold-released",
        "PRIMARY",
        "Lot",
        "LOT-1",
        2,
        {"event_type": "production.material-hold-released", "hold_id": "H-1"},
    )
    projector.apply(release)
    assert projector.apply(release).outcome == "DUPLICATE"
    projection = projector.state.entities[("Lot", "LOT-1")]
    assert projection["hold_id"] is None
    assert projection["hold_reason"] is None
    assert projection["lifecycle_state"] == "IN_PRODUCTION"
    assert projection["execution_state"] == "PROCESSING"


def test_release_for_a_different_hold_fails_closed() -> None:
    projector = Projector(ProjectionState("PRIMARY"))
    projector.apply(event("E-1", 1))
    wrong_hold_release = ProjectionEvent(
        "E-2",
        "production.material-hold-released",
        "PRIMARY",
        "Lot",
        "LOT-1",
        2,
        {"event_type": "production.material-hold-released", "hold_id": "H-OTHER"},
    )
    with pytest.raises(ProjectionGap, match="does not match projected hold"):
        projector.apply(wrong_hold_release)
    assert projector.state.status == "STALE"
    assert projector.state.entities[("Lot", "LOT-1")]["hold_id"] == "H-1"


def test_old_and_gap_events_fail_closed_and_gap_marks_stale() -> None:
    projector = Projector(ProjectionState("PRIMARY"))
    projector.apply(event("E-1", 1))
    with pytest.raises(ProjectionOrderError):
        projector.apply(event("E-0", 1))
    with pytest.raises(ProjectionGap):
        projector.apply(event("E-3", 3))
    assert projector.health()["status"] == "STALE"
    assert projector.health()["freshness"] == "STALE"
    assert (
        projector.health()["degraded_reason"]
        == "projection gap requires reconciliation"
    )


def test_epistemic_class_is_explicit_and_recoverable_degradation_is_visible() -> None:
    projector = Projector(ProjectionState("PRIMARY"))
    observed = event("E-1", 1)
    projector.apply(
        ProjectionEvent(
            observed.event_id,
            observed.event_type,
            observed.world_id,
            observed.aggregate_type,
            observed.aggregate_id,
            observed.aggregate_version,
            {**observed.payload, "epistemic_class": "INFERRED"},
            observed.branch_id,
        )
    )
    projector.mark_degraded("event consumer lag")
    assert projector.query("Lot", "LOT-1")["epistemic_class"] == "INFERRED"  # type: ignore[index]
    assert projector.health()["freshness"] == "DEGRADED"
    assert projector.health()["degraded_reason"] == "event consumer lag"


def test_unknown_epistemic_class_fails_before_projection_effect() -> None:
    projector = Projector(ProjectionState("PRIMARY"))
    item = event("E-1", 1)
    with pytest.raises(ValueError, match="epistemic_class"):
        projector.apply(
            ProjectionEvent(
                item.event_id,
                item.event_type,
                item.world_id,
                item.aggregate_type,
                item.aggregate_id,
                item.aggregate_version,
                {**item.payload, "epistemic_class": "GUESS"},
                item.branch_id,
            )
        )
    assert projector.query("Lot", "LOT-1") is None


def schedule_event(
    event_id: str, *, invalidated: bool = False, **changes
) -> ProjectionEvent:
    activated = {
        "event_type": "planning.schedule-activated",
        "schema_version": 1,
        "aggregate_type": "Schedule",
        "aggregate_id": "SCHEDULE-1",
        "aggregate_version": 1,
        "world_id": "PRIMARY",
        "activation_id": "ACTIVATION-1",
        "proposal_id": "PROPOSAL-1",
        "schedule_id": "SCHEDULE-1",
        "schedule_revision": "schedule-r1",
        "run_id": "run-1",
        "branch_id": "PRIMARY",
        "source_revision": "source-r1",
        "source_digest": "sha256:" + "a" * 64,
        "validator_evidence_id": "validation-1",
        "validator_evidence_digest": "sha256:" + "b" * 64,
        "approval_id": "approval-1",
        "approver_id": "human-1",
        "policy_revision": "policy-r1",
    }
    if invalidated:
        activated = {
            "event_type": "planning.schedule-invalidated",
            "schema_version": 1,
            "aggregate_type": "Schedule",
            "aggregate_id": "SCHEDULE-1",
            "aggregate_version": 2,
            "world_id": "PRIMARY",
            "activation_id": "ACTIVATION-1",
            "schedule_id": "SCHEDULE-1",
            "schedule_revision": "schedule-r1",
            "activated_source_revision": "source-r1",
            "current_source_revision": "source-r2",
            "reason": "SOURCE_REVISION_CHANGED",
        }
    activated.update(changes)
    return ProjectionEvent(
        event_id,
        activated["event_type"],
        "PRIMARY",
        "Schedule",
        activated["aggregate_id"],
        activated["aggregate_version"],
        activated,
        "PRIMARY",
    )


def test_schedule_activation_and_invalidation_project_bound_current_status():
    projector = Projector(ProjectionState("PRIMARY"))

    accepted = projector.apply(schedule_event("E-SCHEDULE-1"))
    active = projector.query("Schedule", "SCHEDULE-1")
    assert accepted.outcome == "PROCESSED"
    assert active is not None
    assert active["schedule_status"] == "ACTIVE"
    assert active["run_id"] == "run-1"
    assert active["schedule_branch_id"] == "PRIMARY"
    assert active["approval_id"] == "approval-1"
    assert active["epistemic_class"] == "ACTUAL"

    projector.apply(schedule_event("E-SCHEDULE-2", invalidated=True))
    invalidated = projector.query("Schedule", "SCHEDULE-1")
    assert invalidated is not None
    assert invalidated["schedule_status"] == "INVALIDATED"
    assert invalidated["current_source_revision"] == "source-r2"


@pytest.mark.parametrize(
    "changes",
    (
        {"world_id": "OTHER"},
        {"schedule_revision": "   "},
        {"source_digest": "not-a-digest"},
        {"unexpected": "authority"},
    ),
)
def test_schedule_projection_rejects_unbound_or_malformed_activation(changes):
    projector = Projector(ProjectionState("PRIMARY"))

    with pytest.raises(ValueError, match="schedule payload"):
        projector.apply(schedule_event("E-SCHEDULE-1", **changes))
    assert projector.query("Schedule", "SCHEDULE-1") is None


def test_schedule_invalidation_must_match_the_projected_activation_source():
    projector = Projector(ProjectionState("PRIMARY"))
    projector.apply(schedule_event("E-SCHEDULE-1"))

    with pytest.raises(ValueError, match="active fact binding mismatch"):
        projector.apply(
            schedule_event(
                "E-SCHEDULE-2",
                invalidated=True,
                activated_source_revision="unrelated-source",
            )
        )


def test_world_and_branch_are_admitted_explicitly() -> None:
    projector = Projector(ProjectionState("PRIMARY", "SIM-A"))
    with pytest.raises(ValueError, match="scope"):
        projector.apply(event("E-1", 1, world="OTHER", branch="SIM-A"))
    with pytest.raises(ValueError, match="scope"):
        projector.apply(event("E-1", 1, branch="PRIMARY"))


@pytest.mark.parametrize(
    (
        "event_type",
        "aggregate_type",
        "aggregate_id",
        "projection_field",
        "source_state",
        "source_revision",
    ),
    (
        (
            "equipment.machine-failed",
            "Equipment",
            "MACHINE-1",
            "equipment_state",
            "opaque-equipment-state",
            "MACHINE-REV-7",
        ),
        (
            "quality.inspection-result",
            "InspectionObservation",
            "INSPECTION-1",
            "quality_state",
            "opaque-quality-state",
            "INSPECTION-REV-3",
        ),
    ),
)
def test_generic_equipment_and_quality_projection_preserve_source_fields(
    event_type: str,
    aggregate_type: str,
    aggregate_id: str,
    projection_field: str,
    source_state: str,
    source_revision: str,
) -> None:
    """Check namespace fallbacks without declaring a runtime contract binding."""
    event_id = f"{aggregate_type}-EVENT-1"
    projector = Projector(ProjectionState("PRIMARY"))
    result = projector.apply(
        ProjectionEvent(
            event_id=event_id,
            event_type=event_type,
            world_id="PRIMARY",
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            aggregate_version=1,
            payload={"state": source_state, "source_revision": source_revision},
        )
    )

    projected = projector.query(aggregate_type, aggregate_id)
    assert result.outcome == "PROCESSED"
    assert projected is not None
    assert projected[projection_field] == source_state
    assert projected["source_event_id"] == event_id
    assert projected["source_revision"] == source_revision
    assert projected["aggregate_version"] == 1
    assert projected["epistemic_class"] == "OBSERVED"
    assert projected["freshness"] == "FRESH"
    assert projector.health()["source_revision"] == event_id
    assert not hasattr(projector, "mutate")


def test_evt002_decode_and_evt003_binding_are_explicit() -> None:
    import json

    payload = event("E-1", 1).payload
    wire = {
        "envelope": {
            "event_id": "E-1",
            "event_type": payload["event_type"],
            "schema_version": 1,
            "producer": "manufacturing-core",
            "world_id": "PRIMARY",
            "correlation_id": "C-1",
            "causation_id": None,
            "trace_id": "T-1",
            "occurred_at": {"clock": "UTC", "value": "2026-01-01T00:00:00Z"},
            "observed_at": "2026-01-01T00:00:01Z",
            "entity_refs": [{"entity_type": "Lot", "id": "LOT-1", "revision": "1"}],
        },
        "payload": payload,
    }
    result = apply_delivery(
        Projector(ProjectionState("PRIMARY")),
        json.dumps(wire).encode(),
        expected_world_id="PRIMARY",
    )
    assert result.outcome == "PROCESSED"
    assert (
        consumer_configuration(
            stream="EVENTS",
            subject="events.>",
            durable="twin-live-v1",
            ack_wait_seconds=5,
            max_deliver=5,
        )["deliver_policy"]
        == "all"
    )


def test_invalid_world_is_rejected_before_effect() -> None:
    import json

    payload = event("E-1", 1).payload
    wire = {
        "envelope": {
            "event_id": "E-1",
            "event_type": payload["event_type"],
            "schema_version": 1,
            "producer": "manufacturing-core",
            "world_id": "OTHER",
            "correlation_id": "C-1",
            "causation_id": None,
            "trace_id": "T-1",
            "occurred_at": {"clock": "UTC", "value": "2026-01-01T00:00:00Z"},
            "observed_at": "2026-01-01T00:00:01Z",
            "entity_refs": [{"entity_type": "Lot", "id": "LOT-1", "revision": "1"}],
        },
        "payload": payload,
    }
    with pytest.raises(ValueError, match="world_id"):
        apply_delivery(
            Projector(ProjectionState("PRIMARY")),
            json.dumps(wire).encode(),
            expected_world_id="PRIMARY",
        )
