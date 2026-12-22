"""Protocol-bound entry point for governed experiment execution.

The caller supplies only the execution identity and selects an executor. The
validated frozen protocol supplies the dataset, scenario, seed set, metrics,
stopping rules, exclusions and resource budget passed to that executor. There
is no ungoverned configuration override path.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError

from .governance import (
    GovernanceError,
    authorize_partition_access,
    content_sha256,
    partition_audit,
    validate_seed_sets,
)


class RunnerConfigurationError(GovernanceError):
    """A requested run does not match its frozen protocol and source records."""


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    """Immutable, protocol-derived inputs delivered to one experiment executor."""

    experiment_definition_id: str
    dataset_version: str
    scenario_version: str
    partition: str
    split_manifest_id: str
    seed_set_id: str
    seeds: tuple[int, ...]
    protocol_freeze_id: str
    protocol_freeze_version: str
    protocol_sha256: str
    hypotheses: tuple[str, ...]
    baseline_definitions: tuple[str, ...]
    primary_metrics: tuple[str, ...]
    secondary_metrics: tuple[str, ...]
    hard_gates: tuple[str, ...]
    mpid: Mapping[str, Any]
    statistical_procedures: tuple[str, ...]
    exclusions: tuple[str, ...]
    stopping_rules: tuple[str, ...]
    compute_budget: Mapping[str, Any]


def _reject_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RunnerConfigurationError("duplicate JSON object key")
        result[key] = value
    return result


def _load_record(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"), object_pairs_hook=_reject_duplicate_pairs
        )
    except RunnerConfigurationError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise RunnerConfigurationError(f"{label}: unreadable JSON record") from error
    if not isinstance(value, dict):
        raise RunnerConfigurationError(f"{label}: JSON object required")
    return value


def _validate_schema(record: Mapping[str, Any], schema_name: str, label: str) -> None:
    schema_path = Path(__file__).parent / "schemas" / schema_name
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(record)
    except (OSError, UnicodeError, json.JSONDecodeError, SchemaError) as error:
        raise RunnerConfigurationError(
            f"{label}: schema unavailable or invalid"
        ) from error
    except ValidationError as error:
        raise RunnerConfigurationError(f"{label}: schema validation failed") from error


def _string_tuple(record: Mapping[str, Any], field: str) -> tuple[str, ...]:
    values = record.get(field)
    if not isinstance(values, list) or any(
        not isinstance(value, str) or not value.strip() for value in values
    ):
        raise RunnerConfigurationError(f"protocol {field}: string array required")
    return tuple(values)


def prepare_execution(
    *,
    split_manifest_path: Path,
    seed_set_path: Path,
    protocol_freeze_path: Path,
    experiment_definition_id: str,
    dataset_version: str,
    scenario_version: str,
    partition: str,
) -> ExecutionPlan:
    """Load and bind every execution input from a frozen protocol.

    A protocol freeze is required for every invocation. `FINAL_TEST` additionally
    passes the explicit sealed-split, frozen-FINAL_SEEDS and exact-binding guard.
    Dataset, scenario and seed identities are selected from the freeze; callers
    cannot replace its procedure, metrics, exclusions, stopping rule or budget.
    """
    if partition not in {"DEVELOPMENT", "CALIBRATION", "FINAL_TEST"}:
        raise RunnerConfigurationError("unsupported execution partition")
    for value, label in (
        (experiment_definition_id, "experiment definition id"),
        (dataset_version, "dataset version"),
        (scenario_version, "scenario version"),
    ):
        if not isinstance(value, str) or not value.strip():
            raise RunnerConfigurationError(f"{label}: non-empty string required")

    split = _load_record(split_manifest_path, "split manifest")
    seed = _load_record(seed_set_path, "seed set")
    freeze = _load_record(protocol_freeze_path, "protocol freeze")
    _validate_schema(split, "split-manifest.v1.schema.json", "split manifest")
    _validate_schema(seed, "seed-set.v1.schema.json", "seed set")
    _validate_schema(freeze, "protocol-freeze.v1.schema.json", "protocol freeze")

    if freeze.get("state") != "FROZEN":
        raise RunnerConfigurationError("execution requires a FROZEN protocol")
    expected_digest = freeze.get("protocol_sha256")
    if expected_digest != content_sha256(freeze, "protocol_sha256"):
        raise RunnerConfigurationError("protocol freeze content digest mismatch")
    audit = partition_audit(split)
    if audit["state"] != "PASS" or not audit["sealed"]:
        raise RunnerConfigurationError(
            "execution requires a sealed, non-overlapping split"
        )
    if validate_seed_sets([seed]):
        raise RunnerConfigurationError("execution seed set is invalid")

    namespace_by_partition = {
        "DEVELOPMENT": "DEV_SEEDS",
        "CALIBRATION": "CAL_SEEDS",
        "FINAL_TEST": "FINAL_SEEDS",
    }
    expected_namespace = namespace_by_partition[partition]
    if (
        seed.get("namespace") != expected_namespace
        or seed.get("freeze_state") != "FROZEN"
    ):
        raise RunnerConfigurationError(
            "seed set namespace/state does not match partition"
        )
    if split.get("dataset_version") != dataset_version:
        raise RunnerConfigurationError(
            "split manifest is bound to another dataset version"
        )
    if dataset_version not in freeze.get("dataset_versions", []):
        raise RunnerConfigurationError("dataset version is absent from frozen protocol")
    if scenario_version not in freeze.get("scenario_versions", []):
        raise RunnerConfigurationError(
            "scenario version is absent from frozen protocol"
        )
    if seed.get("id") not in freeze.get("seed_set_ids", []):
        raise RunnerConfigurationError("seed set is absent from frozen protocol")
    if freeze.get("bindings") != {
        "split_manifest_id": split.get("id"),
        "seed_set_id": seed.get("id"),
        "experiment_definition_id": experiment_definition_id,
    }:
        raise RunnerConfigurationError(
            "protocol freeze binding does not match requested run"
        )
    if not any(
        member.get("partition") == partition
        for member in split.get("members", [])
        if isinstance(member, dict)
    ):
        raise RunnerConfigurationError(
            "split manifest has no members for requested partition"
        )

    authorize_partition_access(
        partition=partition,
        operation="FINAL_EVALUATION"
        if partition == "FINAL_TEST"
        else "EXPERIMENT_EXECUTION",
        split_manifest=split,
        seed_set=seed,
        experiment_definition_id=experiment_definition_id,
        protocol_freeze=freeze,
    )

    mpid = freeze.get("mpid")
    budget = freeze.get("compute_budget")
    if not isinstance(mpid, dict) or not isinstance(budget, dict):
        raise RunnerConfigurationError(
            "protocol MPID and compute budget must be objects"
        )
    return ExecutionPlan(
        experiment_definition_id=experiment_definition_id,
        dataset_version=dataset_version,
        scenario_version=scenario_version,
        partition=partition,
        split_manifest_id=str(split["id"]),
        seed_set_id=str(seed["id"]),
        seeds=tuple(seed["seeds"]),
        protocol_freeze_id=str(freeze["id"]),
        protocol_freeze_version=str(freeze["version"]),
        protocol_sha256=str(expected_digest),
        hypotheses=_string_tuple(freeze, "hypotheses"),
        baseline_definitions=_string_tuple(freeze, "baseline_definitions"),
        primary_metrics=_string_tuple(freeze, "primary_metrics"),
        secondary_metrics=_string_tuple(freeze, "secondary_metrics"),
        hard_gates=_string_tuple(freeze, "hard_gates"),
        mpid=MappingProxyType(dict(mpid)),
        statistical_procedures=_string_tuple(freeze, "statistical_procedures"),
        exclusions=_string_tuple(freeze, "exclusions"),
        stopping_rules=_string_tuple(freeze, "stopping_rules"),
        compute_budget=MappingProxyType(dict(budget)),
    )


def _dispatch_validated(
    plan: ExecutionPlan, executor: Callable[[ExecutionPlan], Any]
) -> Any:
    """Internal executor dispatch after record validation has completed."""
    if not callable(executor):
        raise RunnerConfigurationError("a governed experiment executor is required")
    if not isinstance(plan, ExecutionPlan):
        raise RunnerConfigurationError("a validated execution plan is required")
    return executor(plan)


def run_experiment(
    *,
    split_manifest_path: Path,
    seed_set_path: Path,
    protocol_freeze_path: Path,
    experiment_definition_id: str,
    dataset_version: str,
    scenario_version: str,
    partition: str,
    executor: Callable[[ExecutionPlan], Any],
) -> Any:
    """Validate the approved records before entering an experiment executor."""
    plan = prepare_execution(
        split_manifest_path=split_manifest_path,
        seed_set_path=seed_set_path,
        protocol_freeze_path=protocol_freeze_path,
        experiment_definition_id=experiment_definition_id,
        dataset_version=dataset_version,
        scenario_version=scenario_version,
        partition=partition,
    )
    return _dispatch_validated(plan, executor)
