"""WP-RES-002 runner consumes a validated freeze without final benchmark runs."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TypedDict, cast

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from research_governance.governance import content_sha256  # noqa: E402
from research_governance.runner import (  # noqa: E402
    RunnerConfigurationError,
    prepare_execution,
    run_experiment,
)


class _RunnerArguments(TypedDict):
    split_manifest_path: Path
    seed_set_path: Path
    protocol_freeze_path: Path
    experiment_definition_id: str
    dataset_version: str
    scenario_version: str
    partition: str


def _seal(record: dict[str, Any], field: str) -> dict[str, Any]:
    record[field] = content_sha256(record, field)
    return record


def _write_inputs(
    root: Path, *, freeze_state: str = "FROZEN"
) -> tuple[Path, Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    split = _seal(
        {
            "schema": "cap.split-manifest/v1",
            "id": "split-r1",
            "version": "1.0.0",
            "dataset_version": "dataset-r1",
            "state": "SEALED",
            "members": [
                {
                    "entity_id": "e-dev",
                    "partition": "DEVELOPMENT",
                    "group_ids": ["g-dev"],
                },
                {
                    "entity_id": "e-cal",
                    "partition": "CALIBRATION",
                    "group_ids": ["g-cal"],
                },
                {
                    "entity_id": "e-final",
                    "partition": "FINAL_TEST",
                    "group_ids": ["g-final"],
                },
            ],
        },
        "content_sha256",
    )
    seed = _seal(
        {
            "schema": "cap.seed-set/v1",
            "id": "dev-r1",
            "namespace": "DEV_SEEDS",
            "purpose": "development run",
            "seeds": [7, 19],
            "generator_version": "pcg64-v1",
            "freeze_state": "FROZEN",
        },
        "content_sha256",
    )
    freeze = _seal(
        {
            "schema": "cap.protocol-freeze/v1",
            "id": "protocol-r1",
            "version": "1.0.0",
            "state": freeze_state,
            "hypotheses": ["h1"],
            "baseline_definitions": ["baseline-1"],
            "dataset_versions": ["dataset-r1"],
            "scenario_versions": ["scenario-r1"],
            "seed_set_ids": ["dev-r1"],
            "primary_metrics": ["cycle-time-mae"],
            "secondary_metrics": ["tardiness-mae"],
            "hard_gates": ["all runs valid"],
            "mpid": {"cycle-time-mae": 0.1},
            "statistical_procedures": ["paired-bootstrap"],
            "exclusions": ["invalid simulator run"],
            "stopping_rules": ["fixed seeds"],
            "compute_budget": {"cpu_seconds": 30},
            "bindings": {
                "split_manifest_id": "split-r1",
                "seed_set_id": "dev-r1",
                "experiment_definition_id": "exp-r1",
            },
        },
        "protocol_sha256",
    )
    paths = (root / "split.json", root / "seed.json", root / "freeze.json")
    for path, value in zip(paths, (split, seed, freeze), strict=True):
        path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
    return paths


def _prepare(paths: tuple[Path, Path, Path], **overrides: str) -> Any:
    split, seed, freeze = paths
    arguments: dict[str, object] = {
        "split_manifest_path": split,
        "seed_set_path": seed,
        "protocol_freeze_path": freeze,
        "experiment_definition_id": "exp-r1",
        "dataset_version": "dataset-r1",
        "scenario_version": "scenario-r1",
        "partition": "DEVELOPMENT",
    }
    arguments.update(overrides)
    return prepare_execution(**cast(_RunnerArguments, arguments))


def test_runner_dispatch_receives_only_protocol_derived_execution_plan(
    tmp_path: Path,
) -> None:
    split, seed, freeze = _write_inputs(tmp_path)
    seen: list[Any] = []

    result = run_experiment(
        split_manifest_path=split,
        seed_set_path=seed,
        protocol_freeze_path=freeze,
        experiment_definition_id="exp-r1",
        dataset_version="dataset-r1",
        scenario_version="scenario-r1",
        partition="DEVELOPMENT",
        executor=lambda selected: seen.append(selected) or "ran",
    )

    assert result == "ran"
    assert len(seen) == 1
    plan = seen[0]
    assert plan.seeds == (7, 19)
    assert plan.primary_metrics == ("cycle-time-mae",)
    assert plan.statistical_procedures == ("paired-bootstrap",)
    assert plan.compute_budget["cpu_seconds"] == 30


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("dataset_version", "dataset-other", "another dataset"),
        ("scenario_version", "scenario-other", "absent from frozen protocol"),
        ("experiment_definition_id", "exp-other", "binding does not match"),
        ("partition", "FINAL_TEST", "namespace/state does not match partition"),
    ],
)
def test_runner_rejects_requested_inputs_outside_the_freeze(
    tmp_path: Path, field: str, value: str, message: str
) -> None:
    with pytest.raises(RunnerConfigurationError, match=message):
        _prepare(_write_inputs(tmp_path), **{field: value})


def test_runner_rejects_draft_protocol_before_any_executor_is_called(
    tmp_path: Path,
) -> None:
    paths = _write_inputs(tmp_path, freeze_state="DRAFT")
    calls: list[Any] = []

    with pytest.raises(RunnerConfigurationError, match="FROZEN protocol"):
        split, seed, freeze = paths
        run_experiment(
            split_manifest_path=split,
            seed_set_path=seed,
            protocol_freeze_path=freeze,
            experiment_definition_id="exp-r1",
            dataset_version="dataset-r1",
            scenario_version="scenario-r1",
            partition="DEVELOPMENT",
            executor=lambda selected: calls.append(selected),
        )

    assert calls == []


def test_runner_rejects_a_tampered_protocol_digest(tmp_path: Path) -> None:
    paths = _write_inputs(tmp_path)
    freeze = json.loads(paths[2].read_text(encoding="utf-8"))
    freeze["primary_metrics"] = ["different-metric"]
    paths[2].write_text(json.dumps(freeze), encoding="utf-8")

    with pytest.raises(RunnerConfigurationError, match="content digest mismatch"):
        _prepare(paths)
