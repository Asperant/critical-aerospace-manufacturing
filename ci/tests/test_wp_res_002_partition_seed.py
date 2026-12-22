from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, "tools")

from research_governance.governance import (
    GovernanceError,
    audit_directory,
    authorize_partition_access,
    content_sha256,
    partition_audit,
    validate_seed_sets,
)


def split_manifest() -> dict[str, Any]:
    record = {
        "schema": "cap.split-manifest/v1",
        "id": "SPLIT-RCA-01",
        "version": "1.0.0",
        "dataset_version": "DATA-RCA-01/1.0.0",
        "state": "SEALED",
        "members": [
            {
                "entity_id": "case-dev-01",
                "partition": "DEVELOPMENT",
                "group_ids": ["lot-a"],
            },
            {
                "entity_id": "case-cal-01",
                "partition": "CALIBRATION",
                "group_ids": ["lot-b"],
            },
            {
                "entity_id": "case-final-01",
                "partition": "FINAL_TEST",
                "group_ids": ["lot-c"],
            },
        ],
    }
    record["content_sha256"] = content_sha256(record, "content_sha256")
    return record


def seed_set(identifier: str, namespace: str, values: list[int]) -> dict[str, Any]:
    record = {
        "schema": "cap.seed-set/v1",
        "id": identifier,
        "namespace": namespace,
        "purpose": "paired final study",
        "seeds": values,
        "generator_version": "numpy-pcg64-v1",
        "freeze_state": "FROZEN",
    }
    record["content_sha256"] = content_sha256(record, "content_sha256")
    return record


def freeze() -> dict[str, Any]:
    record = {
        "schema": "cap.protocol-freeze/v1",
        "id": "PF-RQ1-01",
        "version": "1.0.0",
        "state": "FROZEN",
        "hypotheses": ["H1"],
        "baseline_definitions": ["BASE-01"],
        "dataset_versions": ["DATA-RCA-01/1.0.0"],
        "scenario_versions": [],
        "seed_set_ids": ["SEEDS-FINAL-01"],
        "primary_metrics": ["macro_f1"],
        "secondary_metrics": [],
        "hard_gates": ["zero leakage"],
        "mpid": {"macro_f1": 0.03},
        "statistical_procedures": ["paired bootstrap"],
        "exclusions": [],
        "stopping_rules": ["predeclared maximum"],
        "compute_budget": {"max_runs": 1},
        "bindings": {
            "split_manifest_id": "SPLIT-RCA-01",
            "seed_set_id": "SEEDS-FINAL-01",
            "experiment_definition_id": "EXP-RQ1-01",
        },
    }
    record["protocol_sha256"] = content_sha256(record, "protocol_sha256")
    return record


def test_partition_audit_passes_disjoint_entities_and_groups() -> None:
    report = partition_audit(split_manifest())
    assert report["state"] == "PASS"
    assert report["sealed"] is True
    assert report["partition_counts"] == {
        "CALIBRATION": 1,
        "DEVELOPMENT": 1,
        "FINAL_TEST": 1,
    }


@pytest.mark.parametrize("field", ["entity_id", "group_ids"])
def test_partition_audit_fails_cross_partition_overlap(field: str) -> None:
    manifest = split_manifest()
    if field == "entity_id":
        manifest["members"][2][field] = "case-dev-01"
    else:
        manifest["members"][2][field] = ["lot-a"]
    manifest["content_sha256"] = content_sha256(manifest, "content_sha256")
    report = partition_audit(manifest)
    assert report["state"] == "FAIL"
    assert report["entity_overlap" if field == "entity_id" else "group_overlap"]


def test_partition_audit_rejects_unknown_partition_and_state() -> None:
    manifest = split_manifest()
    manifest["members"][0]["partition"] = "VALIDATION"
    manifest["content_sha256"] = content_sha256(manifest, "content_sha256")
    with pytest.raises(GovernanceError, match="unsupported partition"):
        partition_audit(manifest)


def test_partition_audit_rejects_tampered_sealed_manifest() -> None:
    manifest = split_manifest()
    manifest["members"][0]["entity_id"] = "rewritten-after-seal"
    with pytest.raises(GovernanceError, match="content digest mismatch"):
        partition_audit(manifest)
    manifest = split_manifest()
    manifest["state"] = "RELEASED"
    manifest["content_sha256"] = content_sha256(manifest, "content_sha256")
    with pytest.raises(GovernanceError, match="DRAFT or SEALED"):
        partition_audit(manifest)


def test_seed_namespaces_are_disjoint_and_unique() -> None:
    records = [
        seed_set("SEEDS-DEV-01", "DEV_SEEDS", [1, 2]),
        seed_set("SEEDS-CAL-01", "CAL_SEEDS", [11, 12]),
        seed_set("SEEDS-FINAL-01", "FINAL_SEEDS", [21, 22]),
    ]
    assert validate_seed_sets(records) == []
    records[2]["seeds"] = [22, 12]
    assert any(
        "overlapping seed values [12]" in problem
        for problem in validate_seed_sets(records)
    )


def test_seed_set_rejects_duplicates_and_invalid_namespace() -> None:
    record = seed_set("SEEDS-DEV-01", "DEV_SEEDS", [1, 1])
    record["freeze_state"] = "MUTABLE"
    problems = validate_seed_sets([record])
    assert any("duplicate seed within namespace" in problem for problem in problems)
    assert any(
        "freeze_state must be DRAFT or FROZEN" in problem for problem in problems
    )
    record["namespace"] = "FINAL"
    assert any(
        "unsupported namespace" in problem for problem in validate_seed_sets([record])
    )


def test_non_final_partition_access_needs_no_protocol() -> None:
    authorize_partition_access(
        partition="DEVELOPMENT",
        operation="TRAIN",
        split_manifest=split_manifest(),
        seed_set=seed_set("SEEDS-DEV-01", "DEV_SEEDS", [1, 2]),
        experiment_definition_id="EXP-RQ1-01",
        protocol_freeze=None,
    )


@pytest.mark.parametrize("operation", ["TRAIN", "TUNE", "SELECT_MODEL", "VALIDATE"])
def test_final_partition_is_unavailable_to_training_or_selection(
    operation: str,
) -> None:
    with pytest.raises(
        GovernanceError, match="sealed from training, tuning, and selection"
    ):
        authorize_partition_access(
            partition="FINAL_TEST",
            operation=operation,
            split_manifest=split_manifest(),
            seed_set=seed_set("SEEDS-FINAL-01", "FINAL_SEEDS", [21, 22]),
            experiment_definition_id="EXP-RQ1-01",
            protocol_freeze=freeze(),
        )


def test_final_access_requires_an_exact_frozen_protocol_binding() -> None:
    args: dict[str, Any] = {
        "partition": "FINAL_TEST",
        "operation": "FINAL_EVALUATION",
        "split_manifest": split_manifest(),
        "seed_set": seed_set("SEEDS-FINAL-01", "FINAL_SEEDS", [21, 22]),
        "experiment_definition_id": "EXP-RQ1-01",
    }
    with pytest.raises(GovernanceError, match="requires a frozen protocol"):
        authorize_partition_access(**args, protocol_freeze=None)
    draft = freeze()
    draft["state"] = "DRAFT"
    with pytest.raises(GovernanceError, match="not FROZEN"):
        authorize_partition_access(**args, protocol_freeze=draft)
    mismatched = freeze()
    mismatched["bindings"]["seed_set_id"] = "SEEDS-DEV-01"
    mismatched["protocol_sha256"] = content_sha256(mismatched, "protocol_sha256")
    with pytest.raises(GovernanceError, match="does not exactly bind"):
        authorize_partition_access(**args, protocol_freeze=mismatched)
    authorize_partition_access(**args, protocol_freeze=freeze())


def test_final_access_requires_sealed_split_and_final_seed_set() -> None:
    args: dict[str, Any] = {
        "partition": "FINAL_TEST",
        "operation": "FINAL_EVALUATION",
        "split_manifest": split_manifest(),
        "seed_set": seed_set("SEEDS-FINAL-01", "FINAL_SEEDS", [21, 22]),
        "experiment_definition_id": "EXP-RQ1-01",
        "protocol_freeze": freeze(),
    }
    draft = split_manifest()
    draft["state"] = "DRAFT"
    draft["content_sha256"] = content_sha256(draft, "content_sha256")
    with pytest.raises(GovernanceError, match="requires a SEALED split manifest"):
        authorize_partition_access(**(args | {"split_manifest": draft}))
    with pytest.raises(GovernanceError, match="FROZEN FINAL_SEEDS"):
        authorize_partition_access(
            **(args | {"seed_set": seed_set("SEEDS-DEV-01", "DEV_SEEDS", [1, 2])})
        )


def test_audit_directory_reports_overlap_and_seed_reuse(tmp_path: Path) -> None:
    manifest = split_manifest()
    manifest["members"][2]["group_ids"] = ["lot-a"]
    manifest["content_sha256"] = content_sha256(manifest, "content_sha256")
    (tmp_path / "split.json").write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "dev.json").write_text(
        json.dumps(seed_set("SEEDS-DEV-01", "DEV_SEEDS", [1, 2])),
        encoding="utf-8",
    )
    (tmp_path / "final.json").write_text(
        json.dumps(seed_set("SEEDS-FINAL-01", "FINAL_SEEDS", [2, 3])),
        encoding="utf-8",
    )
    report = audit_directory(tmp_path)
    assert report["state"] == "FAIL"
    assert report["split_audits"][0]["group_overlap"]
    assert any(
        "overlapping seed values [2]" in problem for problem in report["problems"]
    )
