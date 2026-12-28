"""MLflow lineage and opt-in candidate registration for M2 v3 history training."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import urllib.parse
from collections.abc import Mapping, Sequence
from typing import Any

from .m2 import M2Dataset, M2ModelPackage, M2Partition
from .mlflow_tracking import M1MlflowError, M1MlflowTracker


class M2MlflowError(M1MlflowError):
    """MLflow could not persist the supplied M2 lineage and evaluation."""


class M2MlflowTracker:
    """M2 lineage and candidate-version client over pinned MLflow REST APIs."""

    def __init__(self, tracking_uri: str, *, timeout_seconds: float = 15.0) -> None:
        self._client = M1MlflowTracker(tracking_uri, timeout_seconds=timeout_seconds)

    def _request(
        self, method: str, path: str, body: bytes | None = None, *, content_type: str
    ) -> dict[str, Any]:
        try:
            return self._client._request(method, path, body, content_type=content_type)
        except M1MlflowError as error:
            raise M2MlflowError(str(error)) from error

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
            raise M2MlflowError(str(error)) from error

    def fail_run(self, run_id: str) -> None:
        self._client.fail_run(run_id)

    @staticmethod
    def _candidate_model_name(prefix: str, algorithm: str) -> str:
        name = f"{prefix}-{algorithm.lower()}"
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,250}", name):
            raise ValueError("M2 registry name prefix contains unsupported characters")
        return name

    @staticmethod
    def _version_tags(value: object) -> dict[str, str]:
        if not isinstance(value, list):
            return {}
        return {
            entry["key"]: entry["value"]
            for entry in value
            if isinstance(entry, Mapping)
            and isinstance(entry.get("key"), str)
            and isinstance(entry.get("value"), str)
        }

    def register_m2_candidates(
        self,
        *,
        packages: Sequence[M2ModelPackage],
        report: Mapping[str, Any],
        experiment_id: str,
        run_id: str,
        registry_name_prefix: str,
        source_manifest_sha256: str,
        source_event_sha256: str,
        nominal_work_profile_sha256: str,
    ) -> tuple[dict[str, str], ...]:
        """Opt-in registration of verified packages as candidate versions only.

        This method does not assign a stage or alias, promote a package, or
        deploy it. ModelPackage identities and lineage remain authoritative.
        """
        if not all(
            value.strip()
            for value in (
                experiment_id,
                run_id,
                registry_name_prefix,
                source_manifest_sha256,
                source_event_sha256,
                nominal_work_profile_sha256,
            )
        ):
            raise ValueError("M2 registry registration identities are required")
        if report.get("training_run_id") != run_id:
            raise M2MlflowError(
                "M2 candidate registration run ID differs from training"
            )
        if (
            report.get("m2_binding_ready") is not True
            or report.get("m2_binding_gaps") != []
        ):
            raise M2MlflowError(
                "M2 candidate registration requires complete Core bindings"
            )
        if report.get("nominal_work_profile_sha256") != nominal_work_profile_sha256:
            raise M2MlflowError("M2 candidate registration profile digest differs")
        if (
            report.get("provenance_class") != "SYNTHETIC"
            or report.get("oracle_data_included") is not False
            or report.get("final_partition_accessed") is not False
        ):
            raise M2MlflowError("M2 candidate registration lineage is not eligible")
        source_export = report.get("source_export")
        if not isinstance(source_export, Mapping) or any(
            source_export.get(field) != digest
            for field, digest in (
                ("manifest_sha256", source_manifest_sha256),
                ("event_history_sha256", source_event_sha256),
            )
        ):
            raise M2MlflowError("M2 candidate registration source hashes differ")
        package_rows = report.get("model_packages")
        if not isinstance(package_rows, list) or len(package_rows) != len(packages):
            raise M2MlflowError("M2 candidate package count differs from report")
        if not packages:
            raise M2MlflowError("M2 candidate registration requires model packages")
        report_by_algorithm: dict[str, Mapping[str, Any]] = {}
        for row in package_rows:
            if not isinstance(row, Mapping):
                raise M2MlflowError("M2 candidate report package row is malformed")
            algorithm = row.get("algorithm")
            if not isinstance(algorithm, str) or algorithm in report_by_algorithm:
                raise M2MlflowError(
                    "M2 candidate report algorithm is invalid or duplicated"
                )
            report_by_algorithm[algorithm] = row
        package_by_algorithm: dict[str, M2ModelPackage] = {}
        for package in packages:
            algorithm = package.predictor.estimator.algorithm.value
            expected = report_by_algorithm.get(algorithm)
            if (
                expected is None
                or package.training_run_id != run_id
                or expected.get("model_version") != package.model_version
                or expected.get("artifact_sha256") != package.artifact_sha256
                or package.predictor.estimator.dataset_version
                != report.get("dataset_version")
                or package.predictor.estimator.split_manifest_sha256
                != report.get("split_manifest_sha256")
            ):
                raise M2MlflowError(
                    "M2 candidate ModelPackage lineage differs from report"
                )
            if algorithm in package_by_algorithm:
                raise M2MlflowError("M2 candidate package algorithm is duplicated")
            package_by_algorithm[algorithm] = package
        if set(package_by_algorithm) != set(report_by_algorithm):
            raise M2MlflowError("M2 candidate package algorithms differ from report")

        registrations: list[dict[str, str]] = []
        for algorithm, package in sorted(package_by_algorithm.items()):
            model_name = self._candidate_model_name(registry_name_prefix, algorithm)
            try:
                model = self._request(
                    "GET",
                    "/api/2.0/mlflow/registered-models/get?"
                    + urllib.parse.urlencode({"name": model_name}),
                    None,
                    content_type="application/json",
                )
            except M2MlflowError as error:
                if "HTTP 404" not in str(error):
                    raise
                model = self._json(
                    "POST",
                    "/api/2.0/mlflow/registered-models/create",
                    {
                        "name": model_name,
                        "tags": [
                            {"key": "cap.model_family", "value": "M2"},
                            {
                                "key": "cap.promotion_authority",
                                "value": "CANONICAL_PLATFORM_ONLY",
                            },
                        ],
                    },
                )
            registered_model = model.get("registered_model")
            if (
                isinstance(registered_model, Mapping)
                and registered_model.get("name") != model_name
            ):
                raise M2MlflowError("MLflow registered model name readback differs")

            package_path = f"m2-model-package-{algorithm.lower()}.json"
            source = f"runs:/{run_id}/artifacts/{package_path}"
            expected_tags = {
                "cap.model_package_sha256": package.artifact_sha256,
                "cap.dataset_version": package.predictor.estimator.dataset_version,
                "cap.split_manifest_sha256": package.predictor.estimator.split_manifest_sha256,
                "cap.source_manifest_sha256": source_manifest_sha256,
                "cap.source_event_history_sha256": source_event_sha256,
                "cap.nominal_work_profile_sha256": nominal_work_profile_sha256,
                "cap.canonical_identity": "ModelPackage",
                "cap.promotion_decision": "NOT_MADE_BY_TRAINING_OR_EVALUATION",
            }
            found = self._json(
                "POST",
                "/api/2.0/mlflow/model-versions/search",
                {"filter": f"name='{model_name}'", "max_results": 1000},
            )
            raw_versions = found.get("model_versions", [])
            if not isinstance(raw_versions, list):
                raise M2MlflowError("MLflow ModelVersion search result is malformed")
            exact: list[str] = []
            for raw_version in raw_versions:
                if not isinstance(raw_version, Mapping):
                    continue
                tags = self._version_tags(raw_version.get("tags"))
                if (
                    raw_version.get("run_id") == run_id
                    and raw_version.get("source") == source
                ):
                    if tags.get("cap.model_package_sha256") != package.artifact_sha256:
                        raise M2MlflowError(
                            "existing M2 ModelVersion has conflicting package lineage"
                        )
                    version = raw_version.get("version")
                    if isinstance(version, str):
                        exact.append(version)
            if len(exact) > 1:
                raise M2MlflowError(
                    "duplicate M2 candidate ModelVersions are ambiguous"
                )
            if exact:
                version = exact[0]
            else:
                created = self._json(
                    "POST",
                    "/api/2.0/mlflow/model-versions/create",
                    {
                        "name": model_name,
                        "source": source,
                        "run_id": run_id,
                        "tags": [
                            {"key": key, "value": value}
                            for key, value in expected_tags.items()
                        ],
                    },
                )
                created_version = created.get("model_version")
                version = (
                    created_version.get("version")
                    if isinstance(created_version, Mapping)
                    else None
                )
                if not isinstance(version, str) or not version:
                    raise M2MlflowError("MLflow candidate registration omitted version")
            readback = self._request(
                "GET",
                "/api/2.0/mlflow/model-versions/get?"
                + urllib.parse.urlencode({"name": model_name, "version": version}),
                None,
                content_type="application/json",
            )
            version_record = readback.get("model_version")
            if not isinstance(version_record, Mapping) or any(
                version_record.get(key) != value
                for key, value in (
                    ("name", model_name),
                    ("version", version),
                    ("source", source),
                    ("run_id", run_id),
                    ("status", "READY"),
                )
            ):
                raise M2MlflowError("MLflow candidate ModelVersion readback differs")
            if version_record.get("current_stage") not in {None, "", "None"}:
                raise M2MlflowError(
                    "candidate registration must not assign a model stage"
                )
            aliases = version_record.get("aliases")
            if aliases not in (None, []):
                raise M2MlflowError(
                    "candidate registration must not assign a model alias"
                )
            readback_tags = self._version_tags(version_record.get("tags"))
            if any(
                readback_tags.get(key) != value for key, value in expected_tags.items()
            ):
                raise M2MlflowError("MLflow candidate ModelVersion lineage tags differ")
            registrations.append(
                {
                    "registered_model_name": model_name,
                    "model_version": version,
                    "source": source,
                    "run_id": run_id,
                    "model_package_sha256": package.artifact_sha256,
                    "dataset_version": package.predictor.estimator.dataset_version,
                    "split_manifest_sha256": package.predictor.estimator.split_manifest_sha256,
                    "status": "READY",
                    "promotion": "NOT_MADE",
                    "stage": "NONE",
                    "alias": "NONE",
                }
            )
        return tuple(registrations)

    def record_m2_registry_registration(
        self,
        *,
        experiment_id: str,
        run_id: str,
        registrations: Sequence[Mapping[str, str]],
    ) -> None:
        if not experiment_id.strip() or not run_id.strip() or not registrations:
            raise ValueError("M2 registry registration readback is required")
        prefix = (
            "/api/2.0/mlflow-artifacts/artifacts/"
            f"{urllib.parse.quote(experiment_id, safe='')}/"
            f"{urllib.parse.quote(run_id, safe='')}/artifacts"
        )
        self._put_artifact(
            prefix,
            "m2-candidate-model-versions.json",
            {
                "schema_version": "m2-candidate-model-versions.v1",
                "run_id": run_id,
                "registration_mode": "OPT_IN_CANDIDATE_ONLY",
                "promotion": "NOT_MADE",
                "deployment": "NOT_MADE",
                "versions": [dict(row) for row in registrations],
            },
        )

    def prepare_m2_run(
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
                        "key": "cap.grouping_policy_version",
                        "value": dataset.grouping_policy_version,
                    },
                    {
                        "key": "cap.source_export_hashes_sha256",
                        "value": hashlib.sha256(
                            json.dumps(
                                [list(pair) for pair in dataset.source_export_hashes],
                                sort_keys=True,
                                separators=(",", ":"),
                            ).encode()
                        ).hexdigest(),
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
    def _m2_metrics(report: Mapping[str, Any]) -> list[dict[str, Any]]:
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

    def log_m2_training(
        self,
        *,
        dataset: M2Dataset,
        packages: Sequence[M2ModelPackage],
        report: Mapping[str, Any],
        dataset_artifact: Mapping[str, Any],
        split_artifact: Mapping[str, Any],
        source_manifest_bytes: bytes | None,
        source_event_history_bytes: bytes | None,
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
            or (
                source_manifest_bytes is not None
                and hashlib.sha256(source_manifest_bytes).hexdigest()
                != source_export.get("manifest_sha256")
            )
            or (
                source_event_history_bytes is not None
                and hashlib.sha256(source_event_history_bytes).hexdigest()
                != source_export.get("event_history_sha256")
            )
        ):
            raise M2MlflowError("M2 source export bytes differ from report lineage")
        expected_source_pairs = [list(pair) for pair in dataset.source_export_hashes]
        if (
            dataset.source_export_hashes
            and source_export.get("exports") != expected_source_pairs
        ):
            raise M2MlflowError(
                "M2 source export hash index differs from DatasetVersion"
            )
        if len(packages) != 2 or any(
            package.training_run_id != run_id
            or package.predictor.estimator.dataset_version != dataset.dataset_version
            or package.predictor.estimator.split_manifest_sha256
            != dataset.split_manifest.manifest_sha256
            for package in packages
        ):
            raise M2MlflowError("M2 package lineage differs from the prepared run")
        calibration_partitions = {
            package.predictor.interval_calibrator.fit_partition for package in packages
        }
        if len(calibration_partitions) != 1:
            raise M2MlflowError("M2 packages disagree on their calibration partition")
        calibration_partition = next(iter(calibration_partitions))
        if calibration_partition not in {"VALIDATION", "CAL"}:
            raise M2MlflowError("M2 calibration partition is unsupported")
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
                        {
                            "key": "calibration_partition",
                            "value": calibration_partition,
                        },
                        {
                            "key": "test_sample_count",
                            "value": str(len(dataset.rows(M2Partition.TEST))),
                        },
                    ],
                    "metrics": self._m2_metrics(report),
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
            if source_manifest_bytes is not None:
                self._put_bytes(
                    prefix, "source-export-manifest.json", source_manifest_bytes
                )
            if source_event_history_bytes is not None:
                self._put_bytes(
                    prefix, "source-event-history.jsonl", source_event_history_bytes
                )
            if dataset.source_export_hashes:
                self._put_artifact(
                    prefix,
                    "source-export-hash-index.json",
                    {
                        "schema_version": "m2-source-export-hash-index.v1",
                        "grouping_policy_version": dataset.grouping_policy_version,
                        "exports": expected_source_pairs,
                    },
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
