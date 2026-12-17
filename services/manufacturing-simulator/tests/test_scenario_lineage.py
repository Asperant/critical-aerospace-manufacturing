"""Versioned ScenarioInstance generation and Oracle-isolation checks (CHG-088)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from jsonschema import Draft202012Validator
from manufacturing_simulator.operations import (
    ScenarioLineageError,
    ScenarioVersionV1,
    SeedSetV1,
    generate_scenario_instance_v1,
)
from manufacturing_simulator.operations.config import FacilityConfig
from ops_fixtures import config

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = json.loads(
    (
        ROOT
        / "services/manufacturing-simulator/contracts/v1/scenario-instance.v1.schema.json"
    ).read_text(encoding="utf-8")
)
Draft202012Validator.check_schema(SCHEMA)
VALIDATOR = Draft202012Validator(
    SCHEMA, format_checker=Draft202012Validator.FORMAT_CHECKER
)


def inputs(
    *, frozen: bool = True
) -> tuple[FacilityConfig, ScenarioVersionV1, SeedSetV1]:
    facility = config(lots=2)
    version = ScenarioVersionV1.from_facility_config(
        facility,
        scenario_id="ops-reentrant",
        version="1.0.0",
        generator_version="simulator-0.1.0",
        horizon=3000,
        frozen=frozen,
    )
    seeds = SeedSetV1(
        seed_set_id="baseline-seeds-v1",
        namespace="test/dep-048",
        purpose="deterministic producer contract test",
        ordered_seeds=(7, 11),
        generator_version="simulator-0.1.0",
        freeze_state="FROZEN",
    )
    return facility, version, seeds


def generate(run_id: str, instance_id: str) -> dict[str, Any]:
    facility, version, seeds = inputs()
    return generate_scenario_instance_v1(
        facility,
        version,
        seeds,
        seed=7,
        simulation_run_id=run_id,
        scenario_instance_id=instance_id,
        branch_id="PRIMARY",
        generated_at=datetime(2026, 12, 17, tzinfo=UTC),
    )


def test_generated_scenario_instance_validates_and_binds_history() -> None:
    document = generate(str(uuid4()), str(uuid4()))

    assert VALIDATOR.is_valid(document), list(VALIDATOR.iter_errors(document))
    assert document["branch_id"] == "PRIMARY"
    assert document["seed"] == 7
    assert document["world_id"] == "world-ops"
    assert document["operational_history"]
    assert all(
        event["provenance"] == "SIMULATION" for event in document["operational_history"]
    )
    assert all(
        "oracle" not in json.dumps(event).lower()
        for event in document["operational_history"]
    )


def test_identical_inputs_produce_identical_replay_and_history_digests() -> None:
    first = generate(str(uuid4()), str(uuid4()))
    second = generate(str(uuid4()), str(uuid4()))

    for field in (
        "configuration_sha256",
        "event_sequence_sha256",
        "final_state_sha256",
        "history_sha256",
    ):
        assert first[field] == second[field]
    assert first["operational_history"] == second["operational_history"]


def test_generation_rejects_nonfrozen_scenario_seed_and_nonprimary_branch() -> None:
    facility, version, seeds = inputs(frozen=False)
    with pytest.raises(ScenarioLineageError, match="SCENARIO_VERSION_NOT_FROZEN"):
        generate_scenario_instance_v1(
            facility,
            version,
            seeds,
            seed=7,
            simulation_run_id=str(uuid4()),
            scenario_instance_id=str(uuid4()),
            branch_id="PRIMARY",
            generated_at=datetime(2026, 12, 17, tzinfo=UTC),
        )


def test_frozen_lineage_inputs_are_defensively_immutable() -> None:
    facility, version, seeds = inputs()
    # Nested dictionaries are mutable in Python, so generation re-verifies the digest.
    version.definition["equipment"][0]["equipment_id"] = "unbound-equipment"
    with pytest.raises(
        ScenarioLineageError, match="SCENARIO_DEFINITION_DIGEST_MISMATCH"
    ):
        generate_scenario_instance_v1(
            facility,
            version,
            seeds,
            seed=7,
            simulation_run_id=str(uuid4()),
            scenario_instance_id=str(uuid4()),
            branch_id="PRIMARY",
            generated_at=datetime(2026, 12, 17, tzinfo=UTC),
        )
    assert seeds.ordered_seeds == (7, 11)

    facility, version, seeds = inputs()
    with pytest.raises(ScenarioLineageError, match="SEED_NOT_IN_SEED_SET"):
        generate_scenario_instance_v1(
            facility,
            version,
            seeds,
            seed=13,
            simulation_run_id=str(uuid4()),
            scenario_instance_id=str(uuid4()),
            branch_id="PRIMARY",
            generated_at=datetime(2026, 12, 17, tzinfo=UTC),
        )
    with pytest.raises(ScenarioLineageError, match="PRIMARY_BRANCH_REQUIRED"):
        generate_scenario_instance_v1(
            facility,
            version,
            seeds,
            seed=7,
            simulation_run_id=str(uuid4()),
            scenario_instance_id=str(uuid4()),
            branch_id="counterfactual",
            generated_at=datetime(2026, 12, 17, tzinfo=UTC),
        )
