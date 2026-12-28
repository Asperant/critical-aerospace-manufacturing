"""M1 export adaptation tests; these fixtures test mapping, not model performance."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from ai_intelligence.predictive.dataset import M1DataError, Partition
from ai_intelligence.predictive.m1_history import (
    build_m1_dataset,
    calibration_evaluation_record,
    train_m1_from_history,
)
from ai_intelligence.predictive.mlflow_tracking import M1MlflowError, M1MlflowTracker


def _fixture_export(directory: Path) -> Path:
    records: list[dict[str, Any]] = []
    run_rows: list[dict[str, Any]] = []
    for seed in (7, 19, 43, 101):
        run_id = f"simrun-{seed}"
        rows = []
        for index, (tick, kind) in enumerate(
            (
                (0, "DISPATCH_STARTED"),
                (10, "EQUIPMENT_FAILED"),
                (20, "EQUIPMENT_REPAIRED"),
                (50, "PROCESS_COMPLETED"),
            )
        ):
            rows.append(
                {
                    "provenance_class": "SYNTHETIC",
                    "scenario_id": "synthetic-test",
                    "scenario_version": "1.0.0",
                    "scenario_family": "failure",
                    "scenario_config_sha256": "sha256:" + "a" * 64,
                    "seed_set_id": "test-seeds",
                    "seed_set_version": "1.0.0",
                    "seed": seed,
                    "simulator_version": "opsem-1",
                    "simulation_time_unit": "us",
                    "world_id": "SYNTHETIC-WORLD",
                    "simulation_run_id": run_id,
                    "scenario_revision_sha256": "sha256:" + "a" * 64,
                    "event_index": index,
                    "simulation_time": {"tick": tick, "unit": "us"},
                    "canonical_references": {"binding_status": "UNBOUND"},
                    "event": {
                        "kind": kind,
                        "time": tick,
                        "world_id": "SYNTHETIC-WORLD",
                        "correlation_id": "MILL-A",
                        "provenance": "SIMULATION",
                        "attributes": {"machine_id": "MILL-A"},
                    },
                }
            )
        lines = [
            json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
            for row in rows
        ]
        run_digest = hashlib.sha256(b"".join(lines)).hexdigest()
        records.extend(rows)
        run_rows.append(
            {
                "scenario_id": "synthetic-test",
                "scenario_version": "1.0.0",
                "seed_set_id": "test-seeds",
                "seed_set_version": "1.0.0",
                "seed": seed,
                "world_id": "SYNTHETIC-WORLD",
                "simulator_version": "opsem-1",
                "scenario_revision_sha256": "sha256:" + "a" * 64,
                "simulation_run_id": run_id,
                "simulation_time": {"start_tick": 0, "horizon_tick": 200, "unit": "us"},
                "event_count": len(rows),
                "event_history_sha256": run_digest,
            }
        )
    lines = [
        json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        for row in records
    ]
    directory.mkdir()
    (directory / "events.jsonl").write_bytes(b"".join(lines))
    manifest = {
        "schema_version": "simulator.operational-history-export.v2",
        "provenance_class": "SYNTHETIC",
        "oracle_data_included": False,
        "scenario": {
            "scenario_id": "synthetic-test",
            "scenario_version": "1.0.0",
        },
        "seed_set": {
            "seed_set_id": "test-seeds",
            "seed_set_version": "1.0.0",
        },
        "event_history_sha256": hashlib.sha256(b"".join(lines)).hexdigest(),
        "runs": run_rows,
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def test_m1_builder_keeps_run_groups_and_only_future_failure_labels(
    tmp_path: Path,
) -> None:
    dataset = build_m1_dataset(_fixture_export(tmp_path / "export"))

    assert len(dataset.source_runs) == 4
    assert {source.simulation_time_unit for source in dataset.source_runs} == {"us"}
    assert all(source.oracle_data_included is False for source in dataset.source_runs)
    assert all(source.provenance_class == "SYNTHETIC" for source in dataset.source_runs)
    assert {
        dataset.split_manifest.assignments[group]
        for group in dataset.split_manifest.assignments
    } == {
        Partition.TRAIN,
        Partition.VALIDATION,
        Partition.TEST,
    }
    short = next(target for target in dataset.targets if "short" in target.horizon_id)
    assert {row.outcomes[short.key].value for row in dataset.examples} == {True, False}
    assert all(row.machine_id == "simulator:MILL-A" for row in dataset.examples)


def test_m1_builder_rejects_digest_or_run_provenance_mismatch(tmp_path: Path) -> None:
    export_dir = _fixture_export(tmp_path / "export")
    event_path = export_dir / "events.jsonl"
    event_path.write_bytes(
        event_path.read_bytes().replace(b"SYNTHETIC-WORLD", b"OTHER-WORLD", 1)
    )

    with pytest.raises(M1DataError, match="digest"):
        build_m1_dataset(export_dir)


def test_m1_builder_rejects_oracle_export(tmp_path: Path) -> None:
    export_dir = _fixture_export(tmp_path / "export")
    manifest_path = export_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["oracle_data_included"] = True
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(M1DataError, match="Oracle-free"):
        build_m1_dataset(export_dir)


def test_training_logs_lineage_metrics_calibration_and_package_without_final(
    tmp_path: Path,
) -> None:
    export_dir = _fixture_export(tmp_path / "export")

    class RecordingTracker(M1MlflowTracker):
        def __init__(self) -> None:
            super().__init__("http://mlflow.test")
            self.json_requests: list[tuple[str, str, dict[str, Any]]] = []
            self.artifacts: dict[str, bytes] = {}

        def _json(
            self, method: str, path: str, value: dict[str, Any]
        ) -> dict[str, Any]:
            self.json_requests.append((method, path, value))
            if path.endswith("get-by-name"):
                return {"experiment": {"experiment_id": "42"}}
            if path.endswith("runs/create"):
                return {"run": {"info": {"run_id": "run-test"}}}
            return {}

        def _request(
            self,
            method: str,
            path: str,
            body: bytes | None = None,
            *,
            content_type: str,
        ) -> dict[str, Any]:
            if method == "GET":
                if path.startswith("/api/2.0/mlflow/runs/get?run_id="):
                    assert path.endswith("run_id=run-test")
                    return {"run": {"info": {"status": "FINISHED"}}}
                assert path.startswith(
                    "/api/2.0/mlflow/experiments/get-by-name?experiment_name="
                )
                return {"experiment": {"experiment_id": "42"}}
            assert method == "PUT"
            assert content_type == "application/octet-stream"
            assert body is not None
            self.artifacts[path.rsplit("/", 1)[-1]] = body
            return {}

    tracker = RecordingTracker()
    dataset = build_m1_dataset(export_dir)
    experiment_id, run_id = tracker.prepare_run(
        dataset,
        experiment_name="m1-synthetic-development",
        model_version="m1-test-v1",
        code_revision="a" * 40,
    )
    training = train_m1_from_history(
        export_dir,
        code_revision="a" * 40,
        training_run_id=run_id,
        model_version="m1-test-v1",
        artifact_ref=(
            f"mlflow-artifacts:/{experiment_id}/{run_id}/artifacts/"
            "m1-model-artifact.bin"
        ),
    )
    tracker.log_training(
        training,
        experiment_id=experiment_id,
        run_id=run_id,
        model_version="m1-test-v1",
    )
    assert run_id == "run-test"
    assert set(tracker.artifacts) == {"m1-model-package.json", "m1-model-artifact.bin"}
    assert (
        tracker.artifacts["m1-model-artifact.bin"]
        == training.model_package.model_artifact
    )
    assert len(training.calibration_evaluations) == 6
    assert {item.partition.value for item in training.calibration_evaluations} == {
        "VALIDATION"
    }
    calibration_records = [
        calibration_evaluation_record(item) for item in training.calibration_evaluations
    ]
    assert len(calibration_records) == 6
    assert all(
        record["scope"] == "VALIDATION_CALIBRATION_ONLY"
        and record["partition"] == "VALIDATION"
        and record["dataset_version"] == dataset.dataset_version
        and record["split_manifest_id"] == dataset.split_manifest.split_id
        and record["sample_count"]
        == record["positive_count"]
        + record["negative_count"]
        + record["censored_count"]
        for record in calibration_records
    )
    with pytest.raises(M1DataError, match="must use VALIDATION"):
        calibration_evaluation_record(
            replace(training.calibration_evaluations[0], partition=Partition.TEST)
        )
    log_batch = next(
        body
        for _, path, body in tracker.json_requests
        if path.endswith("runs/log-batch")
    )
    assert any(
        metric["key"].startswith("calibration/") for metric in log_batch["metrics"]
    )
    assert any(metric["key"].startswith("test/") for metric in log_batch["metrics"])
    metric_keys = [metric["key"] for metric in log_batch["metrics"]]
    assert all(re.fullmatch(r"[A-Za-z0-9_\-. :/]+", key) for key in metric_keys)
    assert len(metric_keys) == len(set(metric_keys))
    assert any("-m1-failure-" in key for key in metric_keys)
    create = next(
        body for _, path, body in tracker.json_requests if path.endswith("runs/create")
    )
    tags = {tag["key"]: tag["value"] for tag in create["tags"]}
    assert tags["cap.dataset_version"] == training.dataset.dataset_version
    assert (
        tags["cap.split_manifest_sha256"]
        == training.dataset.split_manifest.manifest_sha256
    )
    assert tags["cap.oracle_data_included"] == "false"
    assert tags["cap.final_partition_accessed"] == "false"
    assert tags["cap.dataset_version"] == dataset.dataset_version


def test_mlflow_metric_normalization_rejects_name_collisions(tmp_path: Path) -> None:
    export_dir = _fixture_export(tmp_path / "export")
    experiment_id, run_id = "42", "run-test"
    training = train_m1_from_history(
        export_dir,
        code_revision="a" * 40,
        training_run_id=run_id,
        model_version="m1-test-v1",
        artifact_ref=(
            f"mlflow-artifacts:/{experiment_id}/{run_id}/artifacts/"
            "m1-model-artifact.bin"
        ),
    )
    first = training.calibration_evaluations[0]
    second = next(
        evaluation
        for evaluation in training.calibration_evaluations[1:]
        if evaluation.algorithm is first.algorithm
    )
    collision_training = replace(
        training,
        calibration_evaluations=(
            replace(first, target_key="target@v1"),
            replace(second, target_key="target-v1"),
        ),
    )

    with pytest.raises(M1MlflowError, match="collide after MLflow normalization"):
        M1MlflowTracker._metrics(collision_training)


def test_mlflow_readback_rejects_unfinished_run_and_marks_it_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    export_dir = _fixture_export(tmp_path / "export")
    run_id, experiment_id = "run-test", "42"
    training = train_m1_from_history(
        export_dir,
        code_revision="a" * 40,
        training_run_id=run_id,
        model_version="m1-test-v1",
        artifact_ref=(
            f"mlflow-artifacts:/{experiment_id}/{run_id}/artifacts/"
            "m1-model-artifact.bin"
        ),
    )
    tracker = M1MlflowTracker("http://mlflow.test")
    updates: list[str] = []

    def json_request(method: str, path: str, value: dict[str, Any]) -> dict[str, Any]:
        if path.endswith("runs/update"):
            updates.append(value["status"])
            return {}
        assert method == "POST" and path.endswith("runs/log-batch")
        return {}

    def http_request(
        method: str,
        path: str,
        body: bytes | None = None,
        *,
        content_type: str,
    ) -> dict[str, Any]:
        if method == "GET":
            assert path == "/api/2.0/mlflow/runs/get?run_id=run-test"
            return {"run": {"info": {"status": "RUNNING"}}}
        assert method == "PUT" and content_type == "application/octet-stream"
        assert body is not None
        return {}

    monkeypatch.setattr(tracker, "_json", json_request)
    monkeypatch.setattr(tracker, "_request", http_request)
    with pytest.raises(M1MlflowError, match="did not persist the completed run status"):
        tracker.log_training(
            training,
            experiment_id=experiment_id,
            run_id=run_id,
            model_version="m1-test-v1",
        )
    assert updates == ["FINISHED", "FAILED"]
