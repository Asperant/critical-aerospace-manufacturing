"""The concrete BFF reader maps only complete Twin snapshot facts."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from operations_bff.facility_state import facility_state_from_core_snapshot
from operations_bff.overview import SourceUnavailable

FIXTURE = (
    Path(__file__).parents[3]
    / "services/manufacturing-core/contracts/v1/facility-state-snapshot.complete.json"
)


def _snapshot() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_bff_reader_preserves_core_dimensions_and_simulator_provenance() -> None:
    document = _snapshot()
    document["lots"][0]["active_hold_ids"] = ["HOLD-7"]

    result = facility_state_from_core_snapshot(document)

    assert result.revision == document["snapshot_revision"]
    assert result.freshness == "FRESH"
    assert result.equipment[0].revision == "sim-rev-9"
    assert result.equipment[0].equipment_state == "AVAILABLE"
    assert result.equipment[0].maintenance_state == "AVAILABLE"
    assert result.equipment[0].epistemic_class == "OBSERVED"
    assert result.lots[0].revision == "core-rev-1"
    assert result.lots[0].lifecycle_state == "IN_PRODUCTION"
    assert result.lots[0].execution_state == "READY"
    assert result.lots[0].hold_state == "MATERIAL_HOLD:HOLD-7"
    assert result.lots[0].route_position.visit_id == "VISIT-1"
    assert result.lots[0].epistemic_class == "OBSERVED"


def test_bff_mapping_fails_closed_without_simulator_provenance() -> None:
    document = copy.deepcopy(_snapshot())
    document["equipment"][0]["provenance"] = ["missing-source"]

    with pytest.raises(SourceUnavailable):
        facility_state_from_core_snapshot(document)


@pytest.mark.parametrize(
    ("dimension", "value"),
    [("completeness", "PARTIAL"), ("freshness", "STALE")],
)
def test_bff_mapping_rejects_non_current_snapshots(
    dimension: str, value: str
) -> None:
    document = copy.deepcopy(_snapshot())
    document[dimension]["status"] = value

    with pytest.raises(SourceUnavailable):
        facility_state_from_core_snapshot(document)
