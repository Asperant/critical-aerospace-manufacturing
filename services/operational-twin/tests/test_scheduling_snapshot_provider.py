"""WP-TWIN-003 authority-bound SchedulingSnapshot rebuild tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from operational_twin.scheduling_snapshot import SnapshotQueryError, _validate_snapshot
from operational_twin.scheduling_snapshot_provider import build_scheduling_snapshot_v1

ROOT = Path(__file__).resolve().parents[3]


def _inputs() -> tuple[dict, dict]:
    facility = json.loads(
        (
            ROOT
            / "services/manufacturing-core/contracts/v1/facility-state-snapshot.complete.json"
        ).read_text()
    )
    facility["world_id"] = "fixture-world"
    facility["freshness"]["valid_until"] = "2026-12-10T12:05:00Z"
    facility["equipment"][0]["core_revision"] = "equipment-r1"
    facility["equipment"][0]["provenance"] = [
        "core:equipment/M1",
        "simulator:equipment/M1",
    ]
    facility["sources"].append(
        {
            "source_id": "core:equipment/M1",
            "authority": "CORE_CANONICAL",
            "revision": "equipment-r1",
            "effective_at": "2026-12-10T11:59:00Z",
            "epistemic_class": "ACTUAL",
            "correspondence_id": "binding-1",
        }
    )
    facility["lots"][0]["provenance"] = ["core:lot/LOT-1", "simulator:lot/LOT-1"]
    core = {
        "world_id": "fixture-world",
        "branch_id": "PRIMARY",
        "run_id": "fixture-run",
        "snapshot_revision": "sha256:" + "b" * 64,
        "generated_at": "2026-12-10T12:00:00Z",
        "valid_until": "2026-12-10T12:04:00Z",
        "freshness": {"status": "FRESH"},
        "lots": [
            {
                "id": "LOT-1",
                "revision": "core-rev-1",
                "priority": 80,
                "due_at": "2026-12-15T12:00:00Z",
                "route_position": {
                    "route_id": "ROUTE-1",
                    "visit_id": "VISIT-1",
                    "position": 0,
                    "operation_class_id": "CNC",
                },
                "eligible_equipment_ids": ["M1"],
            }
        ],
        "equipment": [{"id": "M1", "revision": "equipment-r1"}],
    }
    return facility, core


def _build(*, facility=None, core=None, schedule=None, now=None):
    base_facility, base_core = _inputs()
    return build_scheduling_snapshot_v1(
        world_id="fixture-world",
        facility=base_facility if facility is None else facility,
        core_facts=base_core if core is None else core,
        active_schedule=schedule,
        now=now or datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
    )


def test_rebuild_joins_current_core_facts_and_simulator_position_with_provenance():
    snapshot = _build()
    assert snapshot["lots"][0] == {
        "id": "LOT-1",
        "revision": "core-rev-1",
        "route_position": {
            "route_id": "ROUTE-1",
            "visit_id": "VISIT-1",
            "position": 0,
            "operation_class_id": "CNC",
        },
        "priority": 80,
        "due_at": "2026-12-15T12:00:00Z",
        "eligible_equipment_ids": ["M1"],
    }
    assert snapshot["equipment"] == [
        {"id": "M1", "revision": "equipment-r1", "maintenance_state": "AVAILABLE"}
    ]
    assert snapshot["freshness"]["valid_until"] == "2026-12-10T12:02:00Z"
    _validate_snapshot(snapshot, "fixture-world")


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (
            lambda f, c: c["lots"][0].update(revision="other-r"),
            "Core revision mismatch",
        ),
        (
            lambda f, c: f["lots"][0].update(route_position=None),
            "route position unavailable",
        ),
        (lambda f, c: c["lots"][0].update(priority=None), "priority"),
        (lambda f, c: c["lots"][0].update(due_at=None), "due_at"),
        (
            lambda f, c: c["lots"][0].update(eligible_equipment_ids=[]),
            "eligibility unavailable",
        ),
        (lambda f, c: f["freshness"].update(status="STALE"), "source is not fresh"),
        (
            lambda f, c: f["completeness"].update(status="PARTIAL"),
            "source is incomplete",
        ),
        (lambda f, c: c.update(world_id="foreign-world"), "source scope mismatch"),
        (
            lambda f, c: c.update(generated_at="2026-12-10T11:00:00Z"),
            "source sample is stale",
        ),
    ],
)
def test_incomplete_or_contradictory_inputs_fail_closed(mutation, message):
    facility, core = _inputs()
    mutation(facility, core)
    with pytest.raises(SnapshotQueryError, match=message):
        _build(facility=facility, core=core)


def test_expired_source_and_revision_or_provenance_mismatch_are_rejected():
    facility, core = _inputs()
    core["valid_until"] = "2026-12-10T11:59:00Z"
    with pytest.raises(SnapshotQueryError, match="source freshness expired"):
        _build(facility=facility, core=core)

    facility, core = _inputs()
    facility["lots"][0]["provenance"] = ["simulator:lot/LOT-1"]
    with pytest.raises(SnapshotQueryError, match="Core provenance mismatch"):
        _build(facility=facility, core=core)


def test_active_schedule_requires_current_world_branch_and_projected_active_state():
    schedule = {
        "aggregate_id": "SCHED-1",
        "world_id": "fixture-world",
        "schedule_branch_id": "PRIMARY",
        "schedule_status": "ACTIVE",
        "schedule_revision": "schedule-r8",
        "source_event_id": "evt-1",
    }
    snapshot = _build(schedule=schedule)
    assert snapshot["current_schedule_version"] == "SCHED-1"

    schedule["schedule_branch_id"] = "OTHER"
    with pytest.raises(SnapshotQueryError, match="active schedule scope mismatch"):
        _build(schedule=schedule)


def test_output_revision_tracks_source_revisions_and_schedule_change():
    without = _build()
    schedule = {
        "aggregate_id": "SCHED-1",
        "world_id": "fixture-world",
        "schedule_branch_id": "PRIMARY",
        "schedule_status": "ACTIVE",
        "schedule_revision": "schedule-r8",
        "source_event_id": "evt-1",
    }
    with_schedule = _build(schedule=schedule)
    assert without["snapshot_revision"] != with_schedule["snapshot_revision"]
    facility, core = _inputs()
    core["lots"][0]["revision"] = "core-rev-2"
    facility["lots"][0]["core_revision"] = "core-rev-2"
    facility["sources"][0]["revision"] = "core-rev-2"
    changed = _build(facility=facility, core=core)
    assert without["snapshot_revision"] != changed["snapshot_revision"]
