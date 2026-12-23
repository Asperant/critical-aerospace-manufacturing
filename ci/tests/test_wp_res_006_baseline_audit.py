"""WP-RES-006 verifies real BaselineRun bindings without rerunning baselines."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from research_governance.baseline_audit import (
    BaselineAuditError,
    audit_baseline_run,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BASELINE_RUNS = (
    REPOSITORY_ROOT / "evidence/WP-RES-001/dev-cal-baselines-2026-12-22/runs"
)
RUNS = (
    ("run-dep124-scheduler-dev-001", "DEVELOPMENT"),
    ("run-dep124-scheduler-cal-001", "CALIBRATION"),
    ("run-dep124-ai_triage-dev-001", "DEVELOPMENT"),
    ("run-dep124-ai_triage-cal-001", "CALIBRATION"),
    ("run-dep124-m1_history-dev-001", "DEVELOPMENT"),
    ("run-dep124-m1_history-cal-001", "CALIBRATION"),
)


@pytest.mark.parametrize(("run_id", "partition"), RUNS)
def test_current_dep124_baseline_runs_are_intact_and_bound(
    run_id: str, partition: str
) -> None:
    result = audit_baseline_run(BASELINE_RUNS / run_id, expected_partition=partition)

    assert result["run_manifest_id"] == run_id
    assert result["partition"] == partition
    assert result["status"] == "SUCCEEDED"
    assert result["integrity_verified"] is True


def _copy_run(tmp_path: Path) -> Path:
    source = BASELINE_RUNS / RUNS[0][0]
    destination = tmp_path / source.name
    shutil.copytree(source, destination)
    return destination


def test_baseline_run_tampering_fails_digest_verification(tmp_path: Path) -> None:
    run_dir = _copy_run(tmp_path)
    baseline_path = run_dir / "baseline-run.json"
    record: dict[str, Any] = json.loads(baseline_path.read_text("utf-8"))
    record["metric_results"]["tampered"] = True
    baseline_path.write_text(json.dumps(record), encoding="utf-8")

    with pytest.raises(BaselineAuditError, match="baseline_run_sha256 mismatch"):
        audit_baseline_run(run_dir)


def test_referenced_metric_byte_change_fails_artifact_verification(
    tmp_path: Path,
) -> None:
    run_dir = _copy_run(tmp_path)
    metrics_path = run_dir / "baseline-metrics.json"
    metrics_path.write_text(metrics_path.read_text("utf-8") + "\n", encoding="utf-8")

    with pytest.raises(BaselineAuditError, match="artifact byte count mismatch"):
        audit_baseline_run(run_dir)


def test_baseline_run_rejects_final_partition_expectation() -> None:
    with pytest.raises(BaselineAuditError, match="partition does not match"):
        audit_baseline_run(BASELINE_RUNS / RUNS[0][0], expected_partition="FINAL_TEST")


def test_artifact_references_cannot_escape_run_directory(tmp_path: Path) -> None:
    run_dir = _copy_run(tmp_path)
    baseline_path = run_dir / "baseline-run.json"
    record: dict[str, Any] = json.loads(baseline_path.read_text("utf-8"))
    record["evidence_refs"][1]["path"] = "../outside.json"
    # Recompute the record digest so the path traversal check is the observed failure.
    from research_governance.governance import content_sha256

    record["baseline_run_sha256"] = content_sha256(record, "baseline_run_sha256")
    baseline_path.write_text(json.dumps(record), encoding="utf-8")

    with pytest.raises(BaselineAuditError, match="must remain inside"):
        audit_baseline_run(run_dir)
