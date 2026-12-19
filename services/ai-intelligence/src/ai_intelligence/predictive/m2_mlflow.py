"""MLflow lineage for M2 v3 history training, without registration or promotion."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from contextlib import suppress
from typing import Any

from .m2 import M2Dataset, M2ModelPackage, M2Partition


class M2MlflowError(RuntimeError):
    """MLflow could not persist the supplied M2 lineage and evaluation."""

    def __init__(self, message: str, *, error_code: str | None = None) -> None:
        self.error_code = error_code
        super().__init__(message)


class M2MlflowTracker:
    """Small pinned-REST client for one completed M2 training lineage."""

    def __init__(self, tracking_uri: str, *, timeout_seconds: float = 15.0) -> None:
        parsed = urllib.parse.urlsplit(tracking_uri)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("MLflow tracking URI must be an HTTP(S) origin")
        if parsed.query or parsed.fragment:
            raise ValueError("MLflow tracking URI cannot include a query or fragment")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("MLflow timeout must be positive and finite")
        self.base_url = tracking_uri.rstrip("/")
        self.timeout_seconds = timeout_seconds

    def _request(
        self, method: str, path: str, body: bytes | None = None, *, content_type: str
    ) -> dict[str, Any]:
        request = urllib.request.Request(
            self.base_url + path,
            data=body,
            method=method,
            headers={"Content-Type": content_type},
        )
        try:
            with urllib.request.urlopen(
                request, timeout=self.timeout_seconds
            ) as response:
                payload = response.read()
        except urllib.error.HTTPError as error:
            detail = ""
            error_code = None
            try:
                value = json.loads(error.read(2048))
                if isinstance(value, dict):
                    if isinstance(value.get("error_code"), str):
                        error_code = value["error_code"]
                    detail = str(value.get("message") or value.get("error_code") or "")
            except (UnicodeError, json.JSONDecodeError):
                detail = ""
            detail = re.sub(
                r"(?i)(password|secret|token)(\s*[:=]\s*)[^\s,;]+",
                r"\1\2[redacted]",
                " ".join(detail.split()),
            )[:300]
            raise M2MlflowError(
                f"MLflow {method} {path} returned HTTP {error.code}"
                + (f": {detail}" if detail else ""),
                error_code=error_code,
            ) from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise M2MlflowError(f"MLflow {method} {path} request failed") from error
        if not payload:
            return {}
        try:
            value = json.loads(payload)
        except (UnicodeError, json.JSONDecodeError) as error:
            raise M2MlflowError("MLflow returned malformed JSON") from error
        if not isinstance(value, dict):
            raise M2MlflowError("MLflow response must be an object")
        return value

    def _json(self, method: str, path: str, value: Mapping[str, Any]) -> dict[str, Any]:
        return self._request(
            method,
            path,
            json.dumps(value, sort_keys=True, separators=(",", ":")).encode(),
            content_type="application/json",
        )

    def _experiment_id(self, name: str) -> str:
        try:
            response = self._request(
                "GET",
                "/api/2.0/mlflow/experiments/get-by-name?"
                + urllib.parse.urlencode({"experiment_name": name}),
                None,
                content_type="application/json",
            )
        except M2MlflowError as error:
            if error.error_code != "RESOURCE_DOES_NOT_EXIST":
                raise
            try:
                response = self._json(
                    "POST",
                    "/api/2.0/mlflow/experiments/create",
                    {"name": name},
                )
            except M2MlflowError as create_error:
                if create_error.error_code != "RESOURCE_ALREADY_EXISTS":
                    raise
                response = self._request(
                    "GET",
                    "/api/2.0/mlflow/experiments/get-by-name?"
                    + urllib.parse.urlencode({"experiment_name": name}),
                    None,
                    content_type="application/json",
                )
            experiment_id = response.get("experiment_id")
            if experiment_id is None:
                experiment = response.get("experiment")
                experiment_id = (
                    experiment.get("experiment_id")
                    if isinstance(experiment, dict)
                    else None
                )
            if isinstance(experiment_id, str) and experiment_id:
                return experiment_id
            raise M2MlflowError(
                "MLflow create-experiment response omitted its identity"
            ) from error
        experiment = response.get("experiment")
        experiment_id = (
            experiment.get("experiment_id") if isinstance(experiment, dict) else None
        )
        if experiment_id is None:
            raise M2MlflowError("MLflow get-experiment response omitted its identity")
        return str(experiment_id)

    def prepare_run(
        self,
        dataset: M2Dataset,
        *,
        experiment_name: str,
        user_id: str,
        model_version: str,
        code_revision: str,
        source_manifest_sha256: str,
        source_event_sha256: str,
        nominal_work_profile_sha256: str,
    ) -> tuple[str, str]:
        if not all(
            value.strip()
            for value in (
                experiment_name,
                user_id,
                model_version,
                code_revision,
                source_manifest_sha256,
                source_event_sha256,
                nominal_work_profile_sha256,
            )
        ):
            raise ValueError("M2 run identity and source digests are required")
        experiment_id = self._experiment_id(experiment_name)
        created = self._json(
            "POST",
            "/api/2.0/mlflow/runs/create",
            {
                "experiment_id": experiment_id,
                "user_id": user_id,
                "start_time": int(time.time() * 1000),
                "tags": [
                    {"key": "mlflow.runName", "value": model_version},
                    {"key": "cap.model_family", "value": "M2"},
                    {"key": "cap.dataset_version", "value": dataset.dataset_version},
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
                        "value": dataset.target.label_definition_version,
                    },
                    {"key": "cap.code_revision", "value": code_revision},
                    {
                        "key": "cap.source_manifest_sha256",
                        "value": source_manifest_sha256,
                    },
                    {
                        "key": "cap.source_event_history_sha256",
                        "value": source_event_sha256,
                    },
                    {
                        "key": "cap.nominal_work_profile_sha256",
                        "value": nominal_work_profile_sha256,
                    },
                    {"key": "cap.provenance_class", "value": "SYNTHETIC"},
                    {"key": "cap.oracle_data_included", "value": "false"},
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
            raise M2MlflowError("MLflow run response omitted its identity")
        return experiment_id, run_id

    @staticmethod
    def _metrics(report: Mapping[str, Any]) -> list[dict[str, Any]]:
        comparison = report.get("baseline_comparison")
        if not isinstance(comparison, Mapping):
            raise M2MlflowError("M2 report omitted its baseline comparison")
        metrics: list[dict[str, Any]] = []
        for side in ("reference", "candidate"):
            evaluation = comparison.get(side)
            if not isinstance(evaluation, Mapping):
                raise M2MlflowError("M2 comparison omitted an evaluation")
            algorithm = evaluation.get("algorithm")
            if not isinstance(algorithm, str) or not algorithm:
                raise M2MlflowError("M2 evaluation omitted its algorithm")
            prefix = f"test/{side}/{algorithm}"
            for name in (
                "sample_count",
                "censored_count",
                "mae",
                "rmse",
                "interval_coverage",
                "mean_interval_width",
                "lower_quantile_loss",
                "upper_quantile_loss",
                "tardiness_sample_count",
                "tardy_count",
                "tardiness_pr_auc",
                "tardiness_precision",
                "tardiness_recall",
                "tardiness_brier_score",
                "tardiness_calibration_error",
            ):
                value = evaluation.get(name)
                if value is None:
                    continue
                numeric = float(value)
                if not math.isfinite(numeric):
                    raise M2MlflowError("M2 metrics must be finite")
                metrics.append(
                    {
                        "key": f"{prefix}/{name}",
                        "value": numeric,
                        "timestamp": int(time.time() * 1000),
                        "step": 0,
                    }
                )
        keys = [item["key"] for item in metrics]
        if len(keys) != len(set(keys)) or any(
            not re.fullmatch(r"[A-Za-z0-9_\-. :/]+", key) for key in keys
        ):
            raise M2MlflowError("M2 MLflow metric names are invalid or duplicated")
        return metrics

    def log_training(
        self,
        *,
        dataset: M2Dataset,
        packages: Sequence[M2ModelPackage],
        report: Mapping[str, Any],
        dataset_artifact: Mapping[str, Any],
        split_artifact: Mapping[str, Any],
        source_manifest_bytes: bytes,
        source_event_history_bytes: bytes,
        experiment_id: str,
        run_id: str,
        model_version: str,
    ) -> None:
        if not experiment_id.strip() or not run_id.strip() or not model_version.strip():
            raise ValueError("M2 experiment, run and model identities are required")
        if report.get("training_run_id") != run_id:
            raise M2MlflowError("M2 training report run ID differs from MLflow")
        if report.get("dataset_version") != dataset.dataset_version:
            raise M2MlflowError("M2 report DatasetVersion differs from training")
        if dataset_artifact.get("dataset_version") != dataset.dataset_version:
            raise M2MlflowError("M2 DatasetVersion artifact differs from training")
        if split_artifact.get("sha256") != dataset.split_manifest.manifest_sha256:
            raise M2MlflowError("M2 SplitManifest artifact differs from training")
        source_export = report.get("source_export")
        if (
            not isinstance(source_export, Mapping)
            or hashlib.sha256(source_manifest_bytes).hexdigest()
            != source_export.get("manifest_sha256")
            or hashlib.sha256(source_event_history_bytes).hexdigest()
            != source_export.get("event_history_sha256")
        ):
            raise M2MlflowError("M2 source export bytes differ from report lineage")
        if len(packages) != 2 or any(
            package.training_run_id != run_id
            or package.predictor.estimator.dataset_version != dataset.dataset_version
            or package.predictor.estimator.split_manifest_sha256
            != dataset.split_manifest.manifest_sha256
            for package in packages
        ):
            raise M2MlflowError("M2 package lineage differs from the prepared run")
        if not dataset.examples:
            raise M2MlflowError("M2 training dataset cannot be empty")
        report_payload = dict(report)
        report_payload["mlflow_recording"] = "RECORDED"
        try:
            algorithms = sorted(
                package.predictor.estimator.algorithm.value for package in packages
            )
            self._json(
                "POST",
                "/api/2.0/mlflow/runs/log-batch",
                {
                    "run_id": run_id,
                    "params": [
                        {"key": "model_version", "value": model_version},
                        {"key": "algorithms", "value": ",".join(algorithms)},
                        {
                            "key": "simulation_time_unit",
                            "value": dataset.examples[0].simulation_time_unit,
                        },
                        {"key": "calibration_partition", "value": "VALIDATION"},
                        {
                            "key": "test_sample_count",
                            "value": str(len(dataset.rows(M2Partition.TEST))),
                        },
                    ],
                    "metrics": self._metrics(report),
                    "tags": [
                        {
                            "key": f"cap.model_package_sha256.{package.predictor.estimator.algorithm.value}",
                            "value": package.artifact_sha256,
                        }
                        for package in packages
                    ],
                },
            )
            prefix = (
                "/api/2.0/mlflow-artifacts/artifacts/"
                f"{urllib.parse.quote(experiment_id, safe='')}/"
                f"{urllib.parse.quote(run_id, safe='')}/artifacts"
            )
            artifacts = [
                ("m2-dataset.json", dataset_artifact),
                ("m2-split-manifest.json", split_artifact),
                *[
                    (
                        f"m2-model-package-{package.predictor.estimator.algorithm.value.lower()}.json",
                        json.loads(package.to_json()),
                    )
                    for package in packages
                ],
            ]
            for name, value in artifacts:
                self._put_artifact(prefix, name, value)
            self._put_bytes(
                prefix, "source-export-manifest.json", source_manifest_bytes
            )
            self._put_bytes(
                prefix, "source-event-history.jsonl", source_event_history_bytes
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
                raise M2MlflowError("MLflow did not persist the completed M2 run")
            self._put_artifact(prefix, "m2-training-report.json", report_payload)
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
                raise M2MlflowError("MLflow did not retain the completed M2 run")
        except Exception:
            self.fail_run(run_id)
            raise

    def fail_run(self, run_id: str) -> None:
        with suppress(M2MlflowError):
            self._json(
                "POST",
                "/api/2.0/mlflow/runs/update",
                {
                    "run_id": run_id,
                    "status": "FAILED",
                    "end_time": int(time.time() * 1000),
                },
            )

    def _put_artifact(self, prefix: str, name: str, value: Mapping[str, Any]) -> None:
        body = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        self._put_bytes(prefix, name, body)

    def _put_bytes(self, prefix: str, name: str, body: bytes) -> None:
        self._request(
            "PUT",
            f"{prefix}/{name}",
            body,
            content_type="application/octet-stream",
        )
