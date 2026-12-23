"""MLflow lineage and immutable artifact recording for M3 runs.

This writes model packages as run artifacts. It does not register, promote, or
deploy them through the MLflow Model Registry.
"""

from __future__ import annotations

import json
import math
import time
import urllib.parse
from collections.abc import Mapping, Sequence
from typing import Any

from .m3 import M3Dataset
from .m3_dataset_artifact import load_m3_dataset_artifact
from .m3_model_package import load_m3_model_package
from .mlflow_tracking import M1MlflowError, M1MlflowTracker


class M3MlflowError(M1MlflowError):
    """MLflow could not persist the supplied M3 lineage and package artifacts."""


class M3MlflowTracker:
    """M3-specific lineage logger over the platform's pinned MLflow REST API."""

    def __init__(self, tracking_uri: str, *, timeout_seconds: float = 15.0) -> None:
        self._client = M1MlflowTracker(tracking_uri, timeout_seconds=timeout_seconds)

    def _request(
        self, method: str, path: str, body: bytes | None = None, *, content_type: str
    ) -> dict[str, Any]:
        try:
            return self._client._request(method, path, body, content_type=content_type)
        except M1MlflowError as error:
            raise M3MlflowError(str(error)) from error

    def _json(self, method: str, path: str, value: Mapping[str, Any]) -> dict[str, Any]:
        return self._request(
            method,
            path,
            json.dumps(value, sort_keys=True, separators=(",", ":")).encode(),
            content_type="application/json",
        )

    def _experiment_id(self, name: str) -> str:
        try:
            return self._client._experiment_id(name)
        except M1MlflowError as error:
            raise M3MlflowError(str(error)) from error

    def fail_run(self, run_id: str) -> None:
        self._client.fail_run(run_id)

    def prepare_m3_run(
        self,
        dataset: M3Dataset,
        *,
        experiment_name: str,
        model_version: str,
        code_revision: str,
        dataset_sha256: str,
    ) -> tuple[str, str]:
        if not all(
            isinstance(value, str) and value.strip()
            for value in (experiment_name, model_version, code_revision, dataset_sha256)
        ):
            raise ValueError("M3 run and source identities are required")
        if len(code_revision) != 40 or any(
            character not in "0123456789abcdef" for character in code_revision
        ):
            raise ValueError("M3 code revision must be a full Git SHA")
        if len(dataset_sha256) != 64 or any(
            character not in "0123456789abcdef" for character in dataset_sha256
        ):
            raise ValueError("M3 DatasetVersion digest must be lowercase SHA-256")
        experiment_id = self._experiment_id(experiment_name)
        worlds = sorted({example.input.world_id for example in dataset.examples})
        run_ids = sorted(
            {example.input.simulation_run_id for example in dataset.examples}
        )
        created = self._json(
            "POST",
            "/api/2.0/mlflow/runs/create",
            {
                "experiment_id": experiment_id,
                "user_id": "m3-training",
                "start_time": int(time.time() * 1000),
                "tags": [
                    {"key": "mlflow.runName", "value": model_version},
                    {"key": "cap.model_family", "value": "M3"},
                    {"key": "cap.dataset_version", "value": dataset.dataset_version},
                    {"key": "cap.dataset_sha256", "value": dataset_sha256},
                    {
                        "key": "cap.split_manifest_sha256",
                        "value": dataset.split_manifest.manifest_sha256,
                    },
                    {
                        "key": "cap.feature_set_version",
                        "value": dataset.feature_set_version,
                    },
                    {
                        "key": "cap.label_definition_version",
                        "value": dataset.label_definition_version,
                    },
                    {
                        "key": "cap.defect_taxonomy_version",
                        "value": dataset.defect_taxonomy_version,
                    },
                    {"key": "cap.code_revision", "value": code_revision},
                    {"key": "cap.world_ids", "value": ",".join(worlds)},
                    {"key": "cap.simulation_run_ids", "value": ",".join(run_ids)},
                    {"key": "cap.final_partition_accessed", "value": "false"},
                    {
                        "key": "cap.promotion_decision",
                        "value": "NOT_MADE_BY_TRAINING_OR_EVALUATION",
                    },
                ],
            },
        )
        run = created.get("run")
        info = run.get("info") if isinstance(run, dict) else None
        run_id = info.get("run_id") if isinstance(info, dict) else None
        if not isinstance(run_id, str) or not run_id:
            raise M3MlflowError("MLflow run response omitted its identity")
        return experiment_id, run_id

    def log_m3_training(
        self,
        *,
        dataset: M3Dataset,
        report: Mapping[str, Any],
        dataset_artifact_bytes: bytes,
        package_artifact_bytes: Sequence[bytes],
        experiment_id: str,
        run_id: str,
        model_version_prefix: str,
        dataset_sha256: str,
    ) -> None:
        if (
            not experiment_id.strip()
            or not run_id.strip()
            or not model_version_prefix.strip()
        ):
            raise ValueError("M3 experiment, run and model identities are required")
        if report.get("training_run_id") != run_id:
            raise M3MlflowError("M3 report run ID differs from MLflow")
        if report.get("dataset_version") != dataset.dataset_version:
            raise M3MlflowError("M3 report DatasetVersion differs from training")
        if report.get("dataset_sha256") != dataset_sha256:
            raise M3MlflowError("M3 report DatasetVersion digest differs from training")
        if (
            report.get("split_manifest_sha256")
            != dataset.split_manifest.manifest_sha256
        ):
            raise M3MlflowError("M3 report SplitManifest differs from training")
        artifact_dataset, artifact_sha256 = load_m3_dataset_artifact(
            dataset_artifact_bytes
        )
        if artifact_sha256 != dataset_sha256 or artifact_dataset != dataset:
            raise M3MlflowError("M3 DatasetVersion artifact differs from training")
        raw_baselines = report.get("baselines")
        if not isinstance(raw_baselines, Mapping) or len(package_artifact_bytes) != len(
            raw_baselines
        ):
            raise M3MlflowError("M3 package count differs from benchmark report")
        expected_packages: dict[str, tuple[str, str]] = {}
        for algorithm, result in raw_baselines.items():
            if not isinstance(algorithm, str) or not isinstance(result, Mapping):
                raise M3MlflowError("M3 baseline report is malformed")
            version, digest = result.get("model_version"), result.get("package_sha256")
            if not isinstance(version, str) or not isinstance(digest, str):
                raise M3MlflowError("M3 baseline package identity is missing")
            expected_packages[algorithm] = (version, digest)

        packages: dict[str, tuple[bytes, str]] = {}
        for package_bytes in package_artifact_bytes:
            try:
                envelope = json.loads(package_bytes)
                artifact = envelope["artifact"]
                algorithm = artifact["estimator"]["algorithm"]
                version = envelope["model_version"]
                digest = envelope["artifact_sha256"]
            except (
                UnicodeDecodeError,
                json.JSONDecodeError,
                KeyError,
                TypeError,
            ) as error:
                raise M3MlflowError("M3 ModelPackage artifact is malformed") from error
            loaded = load_m3_model_package(
                package_bytes,
                expected_package_sha256=digest,
                expected_model_version=version,
            )
            expected_version, expected_digest = expected_packages.get(
                algorithm, ("", "")
            )
            if version != expected_version or digest != expected_digest:
                raise M3MlflowError(
                    "M3 ModelPackage identity differs from benchmark report"
                )
            if loaded.feature_set_version != dataset.feature_set_version:
                raise M3MlflowError(
                    "M3 ModelPackage feature lineage differs from training"
                )
            lineage = artifact.get("lineage")
            if not isinstance(lineage, Mapping) or any(
                lineage.get(key) != expected
                for key, expected in (
                    ("dataset_version", dataset.dataset_version),
                    ("split_manifest_sha256", dataset.split_manifest.manifest_sha256),
                    ("label_definition_version", dataset.label_definition_version),
                    ("defect_taxonomy_version", dataset.defect_taxonomy_version),
                    ("training_run_id", run_id),
                )
            ):
                raise M3MlflowError("M3 ModelPackage lineage differs from prepared run")
            if algorithm in packages:
                raise M3MlflowError("M3 algorithm package is duplicated")
            packages[algorithm] = (package_bytes, digest)
        if set(packages) != set(expected_packages):
            raise M3MlflowError("M3 package algorithms differ from benchmark report")

        metrics: list[dict[str, Any]] = []
        for algorithm, result in sorted(raw_baselines.items()):
            values = result.get("metrics")
            if not isinstance(values, Mapping):
                raise M3MlflowError("M3 baseline metrics are malformed")
            for key, value in sorted(values.items()):
                if isinstance(value, bool) or value is None:
                    continue
                if isinstance(value, int | float) and math.isfinite(float(value)):
                    metrics.append(
                        {"key": f"{algorithm}.{key}", "value": float(value), "step": 0}
                    )
        logged_report = dict(report)
        logged_report["mlflow_recording"] = "RECORDED"
        try:
            self._json(
                "POST",
                "/api/2.0/mlflow/runs/log-batch",
                {
                    "run_id": run_id,
                    "params": [
                        {"key": "model_version_prefix", "value": model_version_prefix},
                        {"key": "calibration_partition", "value": "VALIDATION"},
                        {"key": "evaluation_partition", "value": "TEST"},
                        {"key": "dataset_sha256", "value": dataset_sha256},
                    ],
                    "metrics": metrics,
                    "tags": [
                        {
                            "key": f"cap.model_package_sha256.{algorithm}",
                            "value": digest,
                        }
                        for algorithm, (_, digest) in sorted(packages.items())
                    ],
                },
            )
            prefix = (
                "/api/2.0/mlflow-artifacts/artifacts/"
                f"{urllib.parse.quote(experiment_id, safe='')}/"
                f"{urllib.parse.quote(run_id, safe='')}/artifacts"
            )
            self._put_bytes(prefix, "m3-dataset-version.json", dataset_artifact_bytes)
            split = json.loads(dataset_artifact_bytes)["dataset"]["split_manifest"]
            self._put_artifact(prefix, "m3-split-manifest.json", split)
            for algorithm, (package_bytes, _) in sorted(packages.items()):
                self._put_bytes(
                    prefix,
                    f"m3-model-package-{algorithm.lower()}.json",
                    package_bytes,
                )
            self._json(
                "POST",
                "/api/2.0/mlflow/runs/update",
                {
                    "run_id": run_id,
                    "status": "FINISHED",
                    "end_time": int(time.time() * 1000),
                },
            )
            persisted = self._request(
                "GET",
                "/api/2.0/mlflow/runs/get?"
                + urllib.parse.urlencode({"run_id": run_id}),
                None,
                content_type="application/json",
            )
            run = persisted.get("run")
            info = run.get("info") if isinstance(run, dict) else None
            if not isinstance(info, dict) or info.get("status") != "FINISHED":
                raise M3MlflowError("MLflow did not persist the completed M3 run")
            self._put_artifact(prefix, "m3-training-report.json", logged_report)
        except Exception:
            self.fail_run(run_id)
            raise

    def _put_artifact(self, prefix: str, name: str, value: Mapping[str, Any]) -> None:
        self._put_bytes(
            prefix,
            name,
            json.dumps(
                value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode(),
        )

    def _put_bytes(self, prefix: str, name: str, body: bytes) -> None:
        self._request(
            "PUT",
            f"{prefix}/{name}",
            body,
            content_type="application/octet-stream",
        )
