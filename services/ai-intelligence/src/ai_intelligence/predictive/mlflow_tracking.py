"""Optional MLflow recording for completed M1 history training runs.

Tracking records lineage and evaluation evidence. It does not register,
promote, or deploy a model and uses only the pinned platform MLflow HTTP API.
"""

from __future__ import annotations

import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from contextlib import suppress
from typing import Any

from .m1_history import M1HistoryTraining


class M1MlflowError(RuntimeError):
    """MLflow could not record the supplied M1 training evidence."""


class M1MlflowTracker:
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
            try:
                payload = json.loads(error.read(2048))
                if isinstance(payload, dict):
                    detail = str(
                        payload.get("message") or payload.get("error_code") or ""
                    )
            except (UnicodeError, json.JSONDecodeError):
                detail = ""
            detail = re.sub(
                r"(?i)(password|secret|token)(\s*[:=]\s*)[^\s,;]+",
                r"\1\2[redacted]",
                " ".join(detail.split()),
            )[:300]
            if error.code == 404:
                raise M1MlflowError(
                    "MLflow resource does not exist (HTTP 404)"
                ) from error
            raise M1MlflowError(
                f"MLflow {method} {path} returned HTTP {error.code}"
                + (f": {detail}" if detail else "")
            ) from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise M1MlflowError(f"MLflow {method} {path} request failed") from error
        if not payload:
            return {}
        try:
            value = json.loads(payload)
        except (UnicodeError, json.JSONDecodeError) as error:
            raise M1MlflowError("MLflow returned malformed JSON") from error
        if not isinstance(value, dict):
            raise M1MlflowError("MLflow response must be an object")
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
        except M1MlflowError as error:
            if "HTTP 404" not in str(error):
                raise
            created = self._json(
                "POST", "/api/2.0/mlflow/experiments/create", {"name": name}
            )
            experiment_id = created.get("experiment_id")
            if not isinstance(experiment_id, str) or not experiment_id:
                raise M1MlflowError(
                    "MLflow experiment response omitted its identity"
                ) from error
            return experiment_id
        experiment = response.get("experiment")
        if isinstance(experiment, dict) and experiment.get("experiment_id") is not None:
            return str(experiment["experiment_id"])
        raise M1MlflowError("MLflow get-experiment response omitted its identity")

    @staticmethod
    def _metrics(training: M1HistoryTraining) -> list[dict[str, Any]]:
        metrics: list[dict[str, Any]] = []

        def add(prefix: str, evaluation: Any) -> None:
            values = {
                "sample_count": evaluation.sample_count,
                "positive_count": evaluation.positive_count,
                "negative_count": evaluation.negative_count,
                "censored_count": evaluation.censored_count,
                "brier_score": evaluation.brier_score,
                "calibration_error": evaluation.calibration_error,
                "precision": evaluation.precision,
                "recall": evaluation.recall,
                "pr_auc": evaluation.pr_auc,
                "false_alarms_per_exposure_unit": evaluation.false_alarms_per_exposure_unit,
                "mean_detected_event_lead_time_seconds": evaluation.mean_detected_event_lead_time_seconds,
            }
            for name, value in values.items():
                if value is None:
                    continue
                numeric = float(value)
                if not math.isfinite(numeric):
                    raise M1MlflowError("M1 metrics must be finite")
                metrics.append(
                    {
                        "key": f"{prefix}/{name}",
                        "value": numeric,
                        "timestamp": int(time.time() * 1000),
                        "step": 0,
                    }
                )

        for evaluation in training.calibration_evaluations:
            target_key = evaluation.target_key.replace("@", "-")
            prefix = f"calibration/{evaluation.algorithm.value}/{target_key}"
            add(prefix, evaluation)
        for comparison in training.comparisons:
            for evaluation in (comparison.reference, comparison.candidate):
                target_key = evaluation.target_key.replace("@", "-")
                prefix = f"test/{evaluation.algorithm.value}/{target_key}"
                add(prefix, evaluation)
        keys = [metric["key"] for metric in metrics]
        if len(keys) != len(set(keys)):
            raise M1MlflowError("M1 metric names collide after MLflow normalization")
        if any(not re.fullmatch(r"[A-Za-z0-9_\-. :/]+", key) for key in keys):
            raise M1MlflowError("M1 metric name contains unsupported MLflow characters")
        return metrics

    def prepare_run(
        self,
        dataset: Any,
        *,
        experiment_name: str,
        model_version: str,
        code_revision: str,
    ) -> tuple[str, str]:
        """Create the MLflow run before packaging so package lineage can bind it."""
        if not experiment_name.strip() or not model_version.strip():
            raise ValueError("experiment name and model version must be non-empty")
        experiment_id = self._experiment_id(experiment_name)
        created = self._json(
            "POST",
            "/api/2.0/mlflow/runs/create",
            {
                "experiment_id": experiment_id,
                "start_time": int(time.time() * 1000),
                "tags": [
                    {"key": "mlflow.runName", "value": model_version},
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
                        "value": dataset.label_definition_version,
                    },
                    {"key": "cap.code_revision", "value": code_revision},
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
            raise M1MlflowError("MLflow run response omitted its identity")
        return experiment_id, run_id

    def log_training(
        self,
        training: M1HistoryTraining,
        *,
        experiment_id: str,
        run_id: str,
        model_version: str,
    ) -> None:
        """Log metrics and package artifacts to the exact prepared MLflow run."""
        if not experiment_id.strip() or not run_id.strip() or not model_version.strip():
            raise ValueError("experiment, run and model identities must be non-empty")
        dataset = training.dataset
        package = training.model_package
        if package.manifest.get("dataset_version") != dataset.dataset_version:
            raise M1MlflowError("ModelPackage DatasetVersion does not match training")
        if package.manifest.get("split_manifest_sha256") != (
            dataset.split_manifest.manifest_sha256
        ):
            raise M1MlflowError("ModelPackage SplitManifest does not match training")
        if package.manifest.get("training_run_id") != run_id:
            raise M1MlflowError("ModelPackage training run ID does not match MLflow")
        if package.manifest.get("model_version") != model_version:
            raise M1MlflowError("ModelPackage model version does not match MLflow")
        expected_ref = (
            f"mlflow-artifacts:/{experiment_id}/{run_id}/artifacts/"
            "m1-model-artifact.bin"
        )
        if package.manifest.get("model_artifact_ref") != expected_ref:
            raise M1MlflowError("ModelPackage artifact reference does not match MLflow")
        try:
            self._json(
                "POST",
                "/api/2.0/mlflow/runs/log-batch",
                {
                    "run_id": run_id,
                    "params": [
                        {"key": "model_version", "value": model_version},
                        {"key": "training_algorithm", "value": "B0+B2"},
                        {"key": "calibration_method", "value": "isotonic-validation"},
                        {
                            "key": "source_run_count",
                            "value": str(len(dataset.source_runs)),
                        },
                        {"key": "feature_window_ticks", "value": "50"},
                        {"key": "target_horizons_ticks", "value": "10,30,60"},
                    ],
                    "metrics": self._metrics(training),
                    "tags": [
                        {
                            "key": "cap.model_package_sha256",
                            "value": package.package_sha256,
                        },
                        {
                            "key": "cap.model_artifact_sha256",
                            "value": package.model_artifact_sha256,
                        },
                    ],
                },
            )
            experiment_component = urllib.parse.quote(experiment_id, safe="")
            run_component = urllib.parse.quote(run_id, safe="")
            artifact_prefix = (
                "/api/2.0/mlflow-artifacts/artifacts/"
                f"{experiment_component}/{run_component}/artifacts"
            )
            for name, content in (
                (
                    "m1-model-package.json",
                    json.dumps(
                        dict(package.manifest),
                        sort_keys=True,
                        separators=(",", ":"),
                        default=lambda value: dict(value)
                        if isinstance(value, Mapping)
                        else value,
                    ).encode(),
                ),
                ("m1-model-artifact.bin", package.model_artifact),
            ):
                self._request(
                    "PUT",
                    f"{artifact_prefix}/{name}",
                    content,
                    content_type="application/octet-stream",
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
            persisted_run = persisted.get("run")
            persisted_info = (
                persisted_run.get("info") if isinstance(persisted_run, dict) else None
            )
            if (
                not isinstance(persisted_info, dict)
                or persisted_info.get("status") != "FINISHED"
            ):
                raise M1MlflowError("MLflow did not persist the completed run status")
        except Exception:
            self.fail_run(run_id)
            raise

    def fail_run(self, run_id: str) -> None:
        """Close a prepared MLflow run when training fails before logging."""
        with suppress(M1MlflowError):
            self._json(
                "POST",
                "/api/2.0/mlflow/runs/update",
                {
                    "run_id": run_id,
                    "status": "FAILED",
                    "end_time": int(time.time() * 1000),
                },
            )
