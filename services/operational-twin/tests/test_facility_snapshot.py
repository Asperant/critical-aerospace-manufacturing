"""Core snapshot bootstrap validation and exact scope handling."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from operational_twin.facility_snapshot import (
    FacilitySnapshotError,
    FacilitySnapshotStore,
    _default_schema_path,
)

FIXTURE = (
    Path(__file__).parents[2]
    / "manufacturing-core/contracts/v1/facility-state-snapshot.complete.json"
)


def _document() -> dict[str, Any]:
    document = json.loads(FIXTURE.read_text(encoding="utf-8"))
    document["freshness"]["valid_until"] = (
        datetime.now(UTC) + timedelta(minutes=5)
    ).isoformat()
    return document


def test_installed_image_schema_resolution_uses_copied_core_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image_schema = Path(
        "/app/services/manufacturing-core/contracts/v1/facility-state-snapshot.v1.schema.json"
    )
    monkeypatch.setattr(Path, "is_file", lambda path: path == image_schema)

    assert _default_schema_path() == image_schema


class _Connection:
    def __init__(self) -> None:
        self.row: dict[str, Any] | None = None
        self.fetchone_value: dict[str, Any] | None = None
        self.queries: list[tuple[str, tuple[Any, ...]]] = []

    def execute(self, query: str, params: tuple[Any, ...] = ()):
        self.queries.append((query, params))
        if "SELECT pg_advisory_xact_lock" in query:
            return self
        if "FROM twin.projection_revision" in query:
            self.fetchone_value = None
            return self
        if "FROM twin.facility_snapshot" in query and "FOR UPDATE" in query:
            self.fetchone_value = self.row
            return self
        if "FROM twin.facility_snapshot" in query:
            self.fetchone_value = self.row
            return self
        if query.startswith("INSERT INTO twin.facility_snapshot"):
            self.row = {
                "document": json.loads(params[-1]),
                "projection_status": "FRESH",
                "freshness_status": params[-3],
                "completeness_status": params[-2],
                "simulation_run_id": params[2],
                "snapshot_revision": params[3],
                "snapshot_time": params[4],
            }
            self.fetchone_value = self.row
            return self
        if query.startswith("UPDATE twin.facility_snapshot") and self.row:
            self.row["projection_status"] = "STALE"
        return self

    def fetchone(self):
        return self.fetchone_value


def test_snapshot_validates_and_rejects_foreign_world_or_branch() -> None:
    store = FacilitySnapshotStore()
    document = _document()
    assert (
        store.validate(
            document, expected_world_id="fixture-world", expected_branch_id="PRIMARY"
        )
        == document
    )

    with pytest.raises(FacilitySnapshotError, match="SNAPSHOT_SCOPE_MISMATCH"):
        store.validate(
            document, expected_world_id="OTHER", expected_branch_id="PRIMARY"
        )
    with pytest.raises(FacilitySnapshotError, match="SNAPSHOT_SCOPE_MISMATCH"):
        store.validate(
            document, expected_world_id="fixture-world", expected_branch_id="OTHER"
        )


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("equipment", 0, "equipment_state"), "ORACLE_FAILURE"),
        (("sources", 0, "correspondence_id"), None),
    ],
)
def test_snapshot_projection_rejects_invalid_complete_claims(
    path: tuple[str | int, ...], value: object
) -> None:
    document = copy.deepcopy(_document())
    target: Any = document
    for segment in path[:-1]:
        target = target[segment]
    target[path[-1]] = value

    with pytest.raises(FacilitySnapshotError, match="SNAPSHOT_CONTRACT_INVALID"):
        FacilitySnapshotStore().validate(
            document,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )


def test_snapshot_bootstrap_is_idempotent_and_events_invalidate_the_cut() -> None:
    store = FacilitySnapshotStore()
    connection = _Connection()
    document = _document()

    assert (
        store.replace(
            connection,
            document,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )
        == "APPLIED"
    )
    assert (
        store.replace(
            connection,
            document,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )
        == "UNCHANGED"
    )
    contradictory = copy.deepcopy(document)
    contradictory["equipment"][0]["equipment_state"] = "DOWN"
    with pytest.raises(FacilitySnapshotError, match="SNAPSHOT_REVISION_CONFLICT"):
        store.replace(
            connection,
            contradictory,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )
    assert (
        store.read_current(connection, world_id="fixture-world", branch_id="PRIMARY")
        == document
    )

    store.invalidate(connection, world_id="fixture-world", branch_id="PRIMARY")
    with pytest.raises(
        FacilitySnapshotError, match="SNAPSHOT_NOT_COMPLETE_AND_CURRENT"
    ):
        store.read_current(connection, world_id="fixture-world", branch_id="PRIMARY")


def test_partial_snapshot_is_stored_but_never_exported_as_complete() -> None:
    store = FacilitySnapshotStore()
    connection = _Connection()
    document = _document()
    document["completeness"] = {
        "status": "PARTIAL",
        "missing_facts": ["equipment.M1.maintenance_state"],
    }
    document["equipment"][0]["maintenance_state"] = None
    document["freshness"] = {"status": "FRESH", "valid_until": None}

    assert (
        store.replace(
            connection,
            document,
            expected_world_id="fixture-world",
            expected_branch_id="PRIMARY",
        )
        == "APPLIED"
    )
    with pytest.raises(
        FacilitySnapshotError, match="SNAPSHOT_NOT_COMPLETE_AND_CURRENT"
    ):
        store.read_current(connection, world_id="fixture-world", branch_id="PRIMARY")
