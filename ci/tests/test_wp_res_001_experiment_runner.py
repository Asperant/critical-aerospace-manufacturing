"""Tests for WP-RES-001 experiment runner, ExperimentDefinition, and RunManifest."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from research_governance.experiment_runner import (  # noqa: E402
    ExperimentRunnerError,
    capture_hardware_profile,
    execute_experiment_definition,
    load_experiment_definition,
    main,
)
from research_governance.governance import content_sha256  # noqa: E402


def _seal(record: dict[str, Any], field: str) -> dict[str, Any]:
    record[field] = content_sha256(record, field)
    return record


def _write_experiment_fixture(
    root: Path,
    *,
    release_overrides: dict[str, Any] | None = None,
    executor_id: str = "development-smoke",
    default_partition: str = "DEVELOPMENT",
    seed_namespace: str = "DEV_SEEDS",
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    split = _seal(
        {
            "schema": "cap.split-manifest/v1",
            "id": "split-res001-r1",
            "version": "1.0.0",
            "dataset_version": "dataset-m2-r1",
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
            "id": "dev-seeds-r1",
            "namespace": seed_namespace,
            "purpose": "baseline verification on dev/cal",
            "seeds": [7, 19],
            "generator_version": "pcg64-v1",
            "freeze_state": "FROZEN",
        },
        "content_sha256",
    )
    freeze = _seal(
        {
            "schema": "cap.protocol-freeze/v1",
            "id": "protocol-res001-r1",
            "version": "1.0.0",
            "state": "FROZEN",
            "hypotheses": ["h1"],
            "baseline_definitions": ["RCA-B1", "SCHED-FIFO"],
            "dataset_versions": ["dataset-m2-r1"],
            "scenario_versions": ["scenario-m2-r1"],
            "seed_set_ids": ["dev-seeds-r1"],
            "primary_metrics": ["cycle-time-mae"],
            "secondary_metrics": ["tardiness-mae"],
            "hard_gates": ["zero-leakage"],
            "mpid": {"cycle-time-mae": 0.1},
            "statistical_procedures": ["paired-bootstrap"],
            "exclusions": ["unbound-run"],
            "stopping_rules": ["fixed-seeds"],
            "compute_budget": {"cpu_seconds": 30},
            "bindings": {
                "split_manifest_id": "split-res001-r1",
                "seed_set_id": "dev-seeds-r1",
                "experiment_definition_id": "exp-res001-r1",
            },
        },
        "protocol_sha256",
    )
    release: dict[str, Any] = {
        "schema": "cap.release-manifest/v1",
        "id": "rel-2026-12-22",
        "version": "0.1.0",
        "git_sha": "bc2a3c0c10815050970c186a156dc42a0d3e4f13",
    }
    if release_overrides:
        release.update(release_overrides)

    env = _seal(
        {
            "schema": "cap.environment-manifest/v1",
            "id": "env-evaluation-nvme",
            "profile": "evaluation",
            "python": "3.11",
        },
        "content_sha256",
    )
    defn = _seal(
        {
            "schema": "cap.experiment-definition/v1",
            "id": "exp-res001-r1",
            "version": "1.0.0",
            "lane": "ML-M2",
            "dataset_version": "dataset-m2-r1",
            "scenario_version": "scenario-m2-r1",
            "default_partition": default_partition,
            "executor_id": executor_id,
            "split_manifest_path": "split.json",
            "seed_set_path": "seed.json",
            "protocol_freeze_path": "freeze.json",
            "release_manifest_path": "release.json",
            "environment_manifest_path": "env.json",
        },
        "definition_sha256",
    )
    for name, payload in (
        ("split.json", split),
        ("seed.json", seed),
        ("freeze.json", freeze),
        ("release.json", release),
        ("env.json", env),
        ("experiment.json", defn),
    ):
        (root / name).write_text(
            json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
        )
    return root / "experiment.json"


write_experiment_fixture = _write_experiment_fixture  # shared with the binding tests


def test_hardware_profile_capture_is_valid_and_digest_verified(tmp_path: Path) -> None:
    profile = capture_hardware_profile(tmp_path)
    assert profile["schema"] == "cap.hardware-profile/v1"
    assert profile["cpu_count"] >= 1
    assert profile["profile_sha256"] == content_sha256(profile, "profile_sha256")


def test_execute_experiment_binds_all_identities_and_writes_immutable_manifest(
    tmp_path: Path,
) -> None:
    defn_path = _write_experiment_fixture(tmp_path / "bundle")
    out_dir = tmp_path / "runs"

    manifest = execute_experiment_definition(
        defn_path,
        output_dir=out_dir,
        run_id="run-dev-001",
        repo_root=ROOT,
    )

    assert manifest["schema"] == "cap.run-manifest/v1"
    assert manifest["status"] == "SUCCEEDED"
    assert manifest["partition"] == "DEVELOPMENT"
    assert manifest["release_manifest_id"] == "rel-2026-12-22"
    assert manifest["environment_manifest_id"] == "env-evaluation-nvme"
    assert manifest["seeds"] == [7, 19]
    assert manifest["outputs"]["dry_run"] is True
    assert manifest["manifest_sha256"] == content_sha256(manifest, "manifest_sha256")
    manifest_file = out_dir / "run-dev-001" / "run-manifest.json"
    assert manifest_file.is_file()
    assert (out_dir / "run-dev-001" / "lane-summary.json").is_file()

    # Exclusive creation prevents silently overwriting an existing RunManifest
    with pytest.raises(ExperimentRunnerError, match="already exists"):
        execute_experiment_definition(
            defn_path, output_dir=out_dir, run_id="run-dev-001"
        )


def test_runner_preserves_failed_attempt_manifest_and_blocks_final_partition(
    tmp_path: Path,
) -> None:
    defn_path = _write_experiment_fixture(tmp_path / "bundle")
    out_dir = tmp_path / "runs"

    with pytest.raises(ExperimentRunnerError, match="FINAL_TEST partition"):
        execute_experiment_definition(
            defn_path,
            output_dir=out_dir,
            partition_override="FINAL_TEST",
            run_id="run-final-blocked",
        )
    assert not (out_dir / "run-final-blocked").exists()

    def _failing_executor(*_: Any) -> dict[str, Any]:
        raise RuntimeError("simulated baseline convergence failure")

    with pytest.raises(
        ExperimentRunnerError, match="simulated baseline convergence failure"
    ):
        execute_experiment_definition(
            defn_path,
            output_dir=out_dir,
            run_id="run-failed-001",
            executor=_failing_executor,
        )

    failed_manifest = json.loads(
        (out_dir / "run-failed-001" / "run-manifest.json").read_text(encoding="utf-8")
    )
    assert failed_manifest["status"] == "FAILED"
    assert failed_manifest["error"]["error_type"] == "RuntimeError"
    assert "convergence failure" in failed_manifest["error"]["message"]


def test_runner_rejects_tampered_definition_and_secret_leakage(tmp_path: Path) -> None:
    defn_path = _write_experiment_fixture(
        tmp_path / "secret_bundle",
        release_overrides={"api_token": "leaked-token"},
    )
    with pytest.raises(ExperimentRunnerError, match="forbidden secret"):
        execute_experiment_definition(defn_path, output_dir=tmp_path / "out")

    tampered_path = _write_experiment_fixture(tmp_path / "tampered_bundle")
    raw = json.loads(tampered_path.read_text(encoding="utf-8"))
    raw["lane"] = "TAMPERED-LANE"
    tampered_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ExperimentRunnerError, match="definition_sha256 mismatch"):
        load_experiment_definition(tampered_path)


def test_non_owner_reproducible_cli_invocation_without_home_state(
    tmp_path: Path,
) -> None:
    defn_path = _write_experiment_fixture(
        tmp_path / "portable_bundle",
        default_partition="CALIBRATION",
        seed_namespace="CAL_SEEDS",
    )
    out_dir = tmp_path / "portable_runs"

    assert main(["validate-definition", "--definition", str(defn_path)]) == 0

    clean_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHONPATH": str(ROOT / "tools"),
    }
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "research_governance.experiment_runner",
            "run",
            "--definition",
            str(defn_path),
            "--output-dir",
            str(out_dir),
            "--partition",
            "CALIBRATION",
            "--run-id",
            "nonowner-cal-001",
        ],
        cwd=str(tmp_path),
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    emitted = json.loads(proc.stdout)
    assert emitted["partition"] == "CALIBRATION"
    assert emitted["run_id"] == "nonowner-cal-001"
    assert (out_dir / "nonowner-cal-001" / "run-manifest.json").is_file()


def test_executable_dev_cal_baseline_runners_emit_verified_baseline_runs(
    tmp_path: Path,
) -> None:
    for executor_id in (
        "scheduler-dispatch-baselines",
        "ai-triage-baseline",
        "m1-history-baselines",
    ):
        for partition in ("DEVELOPMENT", "CALIBRATION"):
            ns = "DEV_SEEDS" if partition == "DEVELOPMENT" else "CAL_SEEDS"
            bundle = tmp_path / f"{executor_id}_{partition}"
            defn_path = _write_experiment_fixture(
                bundle,
                executor_id=executor_id,
                default_partition=partition,
                seed_namespace=ns,
            )
            out_dir = bundle / "runs"
            run_id = f"{executor_id}-{partition.lower()}-001"
            manifest = execute_experiment_definition(
                defn_path,
                output_dir=out_dir,
                partition_override=partition,
                run_id=run_id,
                repo_root=ROOT,
            )
            assert manifest["status"] == "SUCCEEDED"
            assert manifest["outputs"]["dry_run"] is False
            run_dir = out_dir / run_id
            baseline_file = run_dir / "baseline-run.json"
            assert baseline_file.is_file()
            baseline = json.loads(baseline_file.read_text(encoding="utf-8"))
            assert baseline["schema"] == "cap.baseline-run/v1"
            assert baseline["status"] == "SUCCEEDED"
            assert baseline["partition"] == partition
            assert baseline["run_manifest_sha256"] == manifest["manifest_sha256"]
            assert baseline["baseline_run_sha256"] == content_sha256(
                baseline, "baseline_run_sha256"
            )
            assert baseline["metric_results"]
            assert baseline["resource_usage"]["peak_rss_bytes"] >= 0
            assert len(baseline["evidence_refs"]) >= 2


def test_executable_baseline_runner_blocks_final_test_partition(
    tmp_path: Path,
) -> None:
    defn_path = _write_experiment_fixture(
        tmp_path / "final_block",
        executor_id="scheduler-dispatch-baselines",
        default_partition="FINAL_TEST",
        seed_namespace="FINAL_SEEDS",
    )
    with pytest.raises(ExperimentRunnerError, match="FINAL_TEST"):
        execute_experiment_definition(
            defn_path,
            output_dir=tmp_path / "out",
            partition_override="FINAL_TEST",
            repo_root=ROOT,
        )
