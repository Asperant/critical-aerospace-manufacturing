"""WP-SIM-007 version and operational-history provenance checks."""

from __future__ import annotations

import hashlib
import json
import sys
from typing import Any, cast

import pytest
from manufacturing_simulator.history_export import main as export_main
from manufacturing_simulator.scenario_library import (
    SCENARIO_REGISTRY,
    SEED_SET_REGISTRY,
    ScenarioLibraryError,
    ScenarioRegistry,
    SeedSet,
    export_jsonl,
    export_operational_history,
)


def test_registry_contains_versioned_scenario_families() -> None:
    families = {scenario.family for scenario in SCENARIO_REGISTRY.versions()}

    assert families == {
        "nominal",
        "bottleneck",
        "failure",
        "maintenance",
        "hold",
        "excursion",
        "rework",
    }
    assert all(scenario.version == "1.0.0" for scenario in SCENARIO_REGISTRY.versions())
    assert SEED_SET_REGISTRY.get("operational-development", "1.0.0").seeds == (
        7,
        19,
        43,
        101,
    )


def test_registry_rejects_duplicate_version_identity() -> None:
    scenario = SCENARIO_REGISTRY.get("synthetic-nominal", "1.0.0")

    with pytest.raises(ScenarioLibraryError, match="duplicate ScenarioVersion"):
        ScenarioRegistry((scenario, scenario))


def test_seedset_rejects_duplicates_and_invalid_seeds() -> None:
    with pytest.raises(ScenarioLibraryError, match="must be unique"):
        SeedSet("development", "1", (7, 7))
    with pytest.raises(ScenarioLibraryError, match="non-negative integer"):
        SeedSet("development", "1", (True,))  # bool is not a seed integer


def test_operational_history_is_repeatable_and_has_synthetic_lineage() -> None:
    scenario = SCENARIO_REGISTRY.get("synthetic-failure", "1.0.0")
    seeds = SeedSet("development", "1", (7, 19))

    first = export_operational_history(scenario, seeds)
    second = export_operational_history(scenario, seeds)
    payload = export_jsonl(first)

    assert first == second
    assert first["schema_version"] == "simulator.operational-history-export.v1"
    assert first["provenance_class"] == "SYNTHETIC"
    assert first["oracle_data_included"] is False
    assert first["scenario"]["simulation_time_unit"] == "us"
    assert first["event_history_sha256"] == hashlib.sha256(payload).hexdigest()
    assert len(first["runs"]) == 2
    assert all(run["event_count"] > 0 for run in first["runs"])
    assert all(
        record["provenance_class"] == "SYNTHETIC"
        and record["scenario_version"] == "1.0.0"
        and record["seed_set_id"] == "development"
        and "oracle" not in str(record["event"]).lower()
        for record in first["records"]
    )


def test_scenario_families_emit_their_declared_operational_events() -> None:
    seed_set = SeedSet("single", "1", (7,))
    expected = {
        "bottleneck": "EQUIPMENT_FAILED",
        "maintenance": "MAINTENANCE_STARTED",
        "hold": "HOLD_PLACED",
        "excursion": "INSPECTION_FAILED",
        "rework": "REWORK_STARTED",
    }

    for family, event_kind in expected.items():
        scenario = SCENARIO_REGISTRY.get(f"synthetic-{family}", "1.0.0")
        history = export_operational_history(scenario, seed_set)
        assert event_kind in {
            cast(dict[str, Any], record["event"])["kind"]
            for record in history["records"]
        }


def test_incomplete_event_budget_cannot_be_exported() -> None:
    scenario = SCENARIO_REGISTRY.get("synthetic-nominal", "1.0.0")

    with pytest.raises(ScenarioLibraryError, match="incomplete simulation"):
        export_operational_history(scenario, SeedSet("one", "1", (1,)), max_events=1)


def test_cli_writes_a_lineage_manifest_and_never_overwrites(
    tmp_path, monkeypatch, capsys
):
    output_dir = tmp_path / "history-v1"
    args = [
        "history-export",
        "--scenario-id",
        "synthetic-nominal",
        "--scenario-version",
        "1.0.0",
        "--seed-set-id",
        "operational-development",
        "--seed-set-version",
        "1.0.0",
        "--output-dir",
        str(output_dir),
    ]
    monkeypatch.setattr(sys, "argv", args)

    assert export_main() == 0
    manifest = json.loads((output_dir / "manifest.json").read_text())
    events = (output_dir / "events.jsonl").read_bytes()
    assert manifest["scenario"]["scenario_version"] == "1.0.0"
    assert manifest["seed_set"]["seeds"] == [7, 19, 43, 101]
    assert manifest["event_history_sha256"] == hashlib.sha256(events).hexdigest()
    assert json.loads(capsys.readouterr().out)["oracle_data_included"] is False

    with pytest.raises(SystemExit):
        export_main()
