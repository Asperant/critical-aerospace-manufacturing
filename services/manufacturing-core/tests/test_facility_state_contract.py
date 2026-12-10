"""Contract-level validation for the additive Core facility-state snapshot."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError

CONTRACTS = Path(__file__).parents[1] / "contracts" / "v1"
SCHEMA = json.loads(
    (CONTRACTS / "facility-state-snapshot.v1.schema.json").read_text(encoding="utf-8")
)
FIXTURE = json.loads(
    (CONTRACTS / "facility-state-snapshot.complete.json").read_text(encoding="utf-8")
)
VALIDATOR = Draft202012Validator(SCHEMA)


def test_complete_facility_snapshot_fixture_validates() -> None:
    VALIDATOR.validate(FIXTURE)


def test_snapshot_keeps_unknown_facts_explicit() -> None:
    partial = json.loads(json.dumps(FIXTURE))
    partial["completeness"] = {
        "status": "PARTIAL",
        "missing_facts": ["equipment.M1.equipment_state"],
    }
    partial["freshness"] = {"status": "DEGRADED", "valid_until": None}
    partial["equipment"][0]["equipment_state"] = None
    partial["sources"][0]["correspondence_id"] = None

    VALIDATOR.validate(partial)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("equipment", 0, "equipment_state"), "ORACLE_FAILURE_LABEL"),
        (("lots", 0, "lifecycle_state"), "PAUSED"),
    ],
)
def test_snapshot_rejects_unregistered_state_taxonomy(
    path: tuple[str | int, ...], value: str
) -> None:
    invalid = json.loads(json.dumps(FIXTURE))
    target = invalid
    for segment in path[:-1]:
        target = target[segment]
    target[path[-1]] = value

    with pytest.raises(ValidationError):
        VALIDATOR.validate(invalid)


def test_snapshot_does_not_collapse_core_and_simulator_revisions() -> None:
    lot = FIXTURE["lots"][0]
    equipment = FIXTURE["equipment"][0]
    assert lot["core_revision"] == "core-rev-1"
    assert lot["simulator_revision"] == "sim-lot-rev-4"
    assert equipment["core_revision"] is None
    assert equipment["simulator_revision"] == "sim-rev-9"


def test_complete_snapshot_cannot_claim_unknown_or_missing_facts() -> None:
    invalid = json.loads(json.dumps(FIXTURE))
    invalid["equipment"][0]["equipment_state"] = None

    with pytest.raises(ValidationError):
        VALIDATOR.validate(invalid)

    invalid = json.loads(json.dumps(FIXTURE))
    invalid["sources"][0]["correspondence_id"] = None

    with pytest.raises(ValidationError):
        VALIDATOR.validate(invalid)

    invalid = json.loads(json.dumps(FIXTURE))
    invalid["completeness"]["missing_facts"] = ["lot.route_position"]

    with pytest.raises(ValidationError):
        VALIDATOR.validate(invalid)
