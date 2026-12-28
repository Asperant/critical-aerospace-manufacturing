"""Build and evaluate reproducible M2 baselines from a verified Simulator v3 export.

The output is a synthetic-data research artifact. This command does not register,
promote, or deploy a model and never reads FINAL or Oracle data.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import platform
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ai_intelligence.predictive.history_v3 import (
    HistoryV3Error,
    build_m2_dataset_from_history_v3,
    build_m2_dataset_from_history_v3_exports,
    load_history_v3_export,
    m2_binding_gaps,
    m2_split_manifest_id_for_export,
    m2_split_manifest_id_for_exports,
)
from ai_intelligence.predictive.m2 import (
    M2IntervalCalibrator,
    M2ModelPackage,
    M2Partition,
    M2Predictor,
    compare_m2_baselines,
    evaluate_m2,
    fit_historical_route_family_mean,
    fit_nominal_remaining_work,
    fit_ridge_regression,
)
from ai_intelligence.predictive.m2_mlflow import M2MlflowTracker


def _read_profile(
    path: Path, exports: Sequence[Any]
) -> tuple[dict[tuple[str, str], float], dict[str, Any]]:
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_UNREADABLE") from error
    if not isinstance(profile, dict):
        raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_SCHEMA_INVALID")
    schema_version = profile.get("schema_version")
    if schema_version not in (
        "m2-nominal-work-profile.v1",
        "m2-nominal-work-profile.v2",
    ):
        raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_SCHEMA_INVALID")
    if not exports:
        raise HistoryV3Error("M2_SCENARIO_PROVENANCE_INVALID")
    reference_scenario = exports[0].manifest.get("scenario")
    if not isinstance(reference_scenario, Mapping):
        raise HistoryV3Error("M2_SCENARIO_PROVENANCE_INVALID")

    shared_fields = (
        "scenario_id",
        "scenario_version",
        "scenario_family",
        "simulator_version",
        "simulation_time_unit",
    )
    for candidate in exports[1:]:
        candidate_scenario = candidate.manifest.get("scenario")
        if not isinstance(candidate_scenario, Mapping) or any(
            candidate_scenario.get(field) != reference_scenario.get(field)
            for field in shared_fields
        ):
            raise HistoryV3Error("M2_CROSS_EXPORT_SCENARIO_MISMATCH")

    if schema_version == "m2-nominal-work-profile.v1":
        for candidate in exports[1:]:
            if candidate.manifest["scenario"].get(
                "config_sha256"
            ) != reference_scenario.get("config_sha256"):
                raise HistoryV3Error("M2_CROSS_EXPORT_SCENARIO_CONFIG_MISMATCH")
        for profile_key, scenario_key in (
            ("scenario_id", "scenario_id"),
            ("scenario_version", "scenario_version"),
            ("scenario_config_sha256", "config_sha256"),
            ("time_unit", "simulation_time_unit"),
        ):
            if profile.get(profile_key) != reference_scenario.get(scenario_key):
                raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_SCENARIO_MISMATCH")
    else:
        for profile_key, scenario_key in (
            ("scenario_id", "scenario_id"),
            ("scenario_version", "scenario_version"),
            ("scenario_family", "scenario_family"),
            ("simulator_version", "simulator_version"),
            ("time_unit", "simulation_time_unit"),
        ):
            if profile.get(profile_key) != reference_scenario.get(scenario_key):
                raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_SCENARIO_MISMATCH")
        allowed_configs = profile.get("allowed_scenario_config_sha256s")
        if (
            not isinstance(allowed_configs, list)
            or not allowed_configs
            or any(
                not isinstance(item, str) or not item.startswith("sha256:")
                for item in allowed_configs
            )
            or len(set(allowed_configs)) != len(allowed_configs)
        ):
            raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_ALLOWED_CONFIGS_INVALID")
        export_configs = {
            candidate.manifest["scenario"].get("config_sha256") for candidate in exports
        }
        if export_configs != set(allowed_configs):
            raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_SCENARIO_MISMATCH")
    if (
        not isinstance(profile.get("profile_id"), str)
        or not profile["profile_id"].strip()
    ):
        raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_ID_INVALID")
    if not isinstance(profile.get("source"), str) or not profile["source"].strip():
        raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_SOURCE_MISSING")
    routes = profile.get("routes")
    if not isinstance(routes, list) or not routes:
        raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_ROUTES_MISSING")
    values: dict[tuple[str, str], float] = {}
    for route in routes:
        if not isinstance(route, dict):
            raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_ROUTE_INVALID")
        identity = route.get("id")
        revision = route.get("revision")
        value = route.get("nominal_remaining_work")
        if (
            not isinstance(identity, str)
            or not identity
            or not isinstance(revision, str)
            or not revision
            or isinstance(value, bool)
            or not isinstance(value, int | float)
        ):
            raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_ROUTE_INVALID")
        key = (identity, revision)
        if key in values:
            raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_ROUTE_DUPLICATED")
        values[key] = float(value)
    return values, profile


def _evaluation_dict(evaluation: Any) -> dict[str, Any]:
    return {
        name: (
            value.value if hasattr(value, "value") and name == "algorithm" else value
        )
        for name, value in (
            (field, getattr(evaluation, field))
            for field in evaluation.__dataclass_fields__
        )
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--export-dir",
        type=Path,
        action="append",
        required=True,
        help="Immutable Simulator export directory; repeat for cross-export v2 datasets.",
    )
    parser.add_argument("--nominal-work-profile", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--split-version", choices=("1", "2"), default="1")
    parser.add_argument(
        "--split-assignments",
        type=Path,
        help="JSON object mapping every computed v2 lineage group ID to TRAIN/VALIDATION/CAL/TEST.",
    )
    parser.add_argument(
        "--mlflow-tracking-uri",
        default=os.environ.get("MLFLOW_TRACKING_URI"),
        help="Optional MLflow tracking origin; when configured, failures stop the run.",
    )
    parser.add_argument(
        "--mlflow-experiment",
        default="cap-m2-history-v3",
        help="Existing MLflow experiment name for M2 lineage.",
    )
    parser.add_argument(
        "--mlflow-register-candidates",
        action="store_true",
        help="Opt in to MLflow candidate ModelVersion registration after validated training.",
    )
    parser.add_argument(
        "--mlflow-registry-name-prefix",
        help="Required model-name prefix when candidate registration is enabled.",
    )
    parser.add_argument(
        "--include-ridge",
        action="store_true",
        help="Also fit, calibrate, evaluate, and package B2_RIDGE_REGRESSION.",
    )
    args = parser.parse_args()
    if args.mlflow_register_candidates and not args.mlflow_tracking_uri:
        parser.error("candidate ModelVersion registration requires MLflow tracking")
    if args.mlflow_register_candidates and not args.mlflow_registry_name_prefix:
        parser.error(
            "candidate ModelVersion registration requires a registry name prefix"
        )
    if args.mlflow_registry_name_prefix and not args.mlflow_register_candidates:
        parser.error("registry name prefix requires --mlflow-register-candidates")

    exports = tuple(load_history_v3_export(path) for path in args.export_dir)
    if args.split_version == "1" and (len(exports) != 1 or args.split_assignments):
        parser.error("v1 requires one export and does not accept v2 split assignments")
    if args.split_version == "2" and (len(exports) < 2 or not args.split_assignments):
        parser.error(
            "v2 requires at least two exports and an explicit split assignment file"
        )
    for export in exports:
        if export.manifest.get("provenance_class") != "SYNTHETIC":
            parser.error(
                "this research run accepts only the declared synthetic export lane"
            )
        if export.manifest.get("oracle_data_included") is not False:
            parser.error("Oracle-containing exports are denied")
        gaps = m2_binding_gaps(export)
        if gaps:
            parser.error("M2 export binding gaps: " + ", ".join(gaps))
    export = exports[0]
    try:
        nominal_work, profile = _read_profile(args.nominal_work_profile, exports)
    except HistoryV3Error as error:
        if str(error) == "M2_CROSS_EXPORT_SCENARIO_CONFIG_MISMATCH":
            parser.error("cross-export M2 dataset scenarios must match exactly")
        if str(error) == "M2_CROSS_EXPORT_SCENARIO_MISMATCH":
            parser.error("cross-export M2 dataset scenarios must match")
        raise
    profile_bytes = args.nominal_work_profile.read_bytes()
    profile_sha256 = hashlib.sha256(profile_bytes).hexdigest()
    if args.split_version == "2":
        try:
            split_payload = json.loads(
                args.split_assignments.read_text(encoding="utf-8")
            )
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            parser.error(f"v2 split assignment file is unreadable: {error}")
        if not isinstance(split_payload, dict):
            parser.error("v2 split assignment file must be a JSON object")
        try:
            split_assignments = {
                key: M2Partition(value) for key, value in split_payload.items()
            }
            dataset = build_m2_dataset_from_history_v3_exports(
                exports,
                nominal_remaining_work_by_route=nominal_work,
                nominal_work_profile_sha256=profile_sha256,
                feature_set_version="m2-history-v3-features-v2",
                label_definition_version="remaining-cycle-time-v1",
                split_id=m2_split_manifest_id_for_exports(exports),
                split_assignments=split_assignments,
            )
        except (KeyError, TypeError, ValueError, HistoryV3Error) as error:
            parser.error(f"v2 DatasetVersion construction failed: {error}")
    else:
        dataset = build_m2_dataset_from_history_v3(
            export,
            nominal_remaining_work_by_route=nominal_work,
            nominal_work_profile_sha256=profile_sha256,
            feature_set_version="m2-history-v3-features-v1",
            label_definition_version="remaining-cycle-time-v1",
            split_id=m2_split_manifest_id_for_export(export),
            split_version=args.split_version,
        )

    fitted = [
        fit_nominal_remaining_work(dataset),
        fit_historical_route_family_mean(dataset),
    ]
    if args.include_ridge:
        fitted.append(
            fit_ridge_regression(dataset, dataset.feature_names(), l2_penalty=1.0)
        )
    estimators = tuple(fitted)
    predictors = tuple(
        M2Predictor(
            estimator,
            M2IntervalCalibrator.fit(
                estimator,
                dataset,
                coverage_level=0.8,
                version=f"{estimator.algorithm.value.lower()}-calibration-v1",
            ),
        )
        for estimator in estimators
    )
    comparison = compare_m2_baselines(predictors[0], predictors[-1], dataset)
    evaluations = tuple(evaluate_m2(predictor, dataset) for predictor in predictors)
    if len(args.export_dir) == 1:
        source_manifest_bytes = (args.export_dir[0] / "manifest.json").read_bytes()
        source_event_history_bytes = (args.export_dir[0] / "events.jsonl").read_bytes()
        source_manifest_sha256 = hashlib.sha256(source_manifest_bytes).hexdigest()
        source_event_sha256 = hashlib.sha256(source_event_history_bytes).hexdigest()
    else:
        source_manifest_bytes = None
        source_event_history_bytes = None
        source_manifest_sha256 = hashlib.sha256(
            json.dumps(
                [item[0] for item in dataset.source_export_hashes],
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        source_event_sha256 = hashlib.sha256(
            json.dumps(
                [item[1] for item in dataset.source_export_hashes],
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
    model_version = f"m2-baselines-{dataset.dataset_version[-16:]}"
    tracker = (
        M2MlflowTracker(args.mlflow_tracking_uri) if args.mlflow_tracking_uri else None
    )
    experiment_id = ""
    if tracker is not None:
        experiment_id, training_run_id = tracker.prepare_m2_run(
            dataset,
            experiment_name=args.mlflow_experiment,
            user_id=getpass.getuser(),
            model_version=model_version,
            code_revision=args.source_revision,
            source_manifest_sha256=source_manifest_sha256,
            source_event_sha256=source_event_sha256,
            nominal_work_profile_sha256=profile_sha256,
        )
    else:
        training_run_id = "offline-" + dataset.dataset_version.removeprefix(
            "m2-history-v3:"
        )
    packages = tuple(
        M2ModelPackage(
            model_version=f"{estimator.algorithm.value.lower()}-{dataset.dataset_version[-16:]}",
            training_run_id=training_run_id,
            source_revision=args.source_revision,
            runtime_environment=f"CPython {platform.python_version()} / {platform.platform()}",
            random_seed=None,
            predictor=predictor,
            label_definition_version=dataset.target.label_definition_version,
            evaluation=evaluation,
            artifact_format_version=(
                "m2-model-package-v2"
                if args.split_version == "2"
                else "m2-model-package-v1"
            ),
        )
        for estimator, predictor, evaluation in zip(
            estimators, predictors, evaluations, strict=True
        )
    )

    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    split_payload = {
        "schema_version": "m2-split-manifest-evidence.v1",
        "split_id": dataset.split_manifest.split_id,
        "version": dataset.split_manifest.version,
        "grouping_policy_version": dataset.split_manifest.grouping_policy_version,
        "frozen": dataset.split_manifest.frozen,
        "assignments": {
            key: value.value
            for key, value in sorted(dataset.split_manifest.assignments.items())
        },
        "sha256": dataset.split_manifest.manifest_sha256,
    }
    dataset_payload = {
        "schema_version": "m2-history-v3-dataset-evidence.v1",
        "dataset_version": dataset.dataset_version,
        "source_manifest_sha256": source_manifest_sha256,
        "source_event_history_sha256": source_event_sha256,
        "source_export_hashes": [list(pair) for pair in dataset.source_export_hashes],
        "grouping_policy_version": dataset.grouping_policy_version,
        "nominal_work_profile_id": profile["profile_id"],
        "nominal_work_profile_sha256": profile_sha256,
        "feature_set_version": dataset.feature_set_version,
        "label_definition_version": dataset.target.label_definition_version,
        "sample_count": len(dataset.examples),
        "samples": [
            {
                "sample_id": example.sample_id,
                "simulation_run_id": example.simulation_run_id,
                "lot_id": example.lot_id,
                "split_group_id": example.split_group_id,
                "partition": dataset.split_manifest.assignments[
                    example.split_group_id
                ].value,
                "prediction_time": example.prediction_time,
                "actual_completion_time": example.outcome.actual_completion_time,
                "remaining_cycle_time": example.remaining_cycle_time,
                "due_date_label": example.tardy,
            }
            for example in dataset.examples
        ],
        "provenance_class": "SYNTHETIC",
        "oracle_data_included": False,
        "final_partition_accessed": False,
    }
    report = {
        "schema_version": "m2-history-v3-training-evidence.v1",
        "training_run_id": training_run_id,
        "dataset_version": dataset.dataset_version,
        "split_manifest_id": dataset.split_manifest.split_id,
        "split_manifest_sha256": dataset.split_manifest.manifest_sha256,
        "feature_set_version": dataset.feature_set_version,
        "label_definition_version": dataset.target.label_definition_version,
        "partition_counts": {
            partition.value: len(dataset.rows(partition))
            for partition in (
                M2Partition.TRAIN,
                M2Partition.VALIDATION,
                M2Partition.CAL,
                M2Partition.TEST,
            )
        },
        "calibration_partition": "CAL" if args.split_version == "2" else "VALIDATION",
        "calibration_sample_counts": [
            predictor.interval_calibrator.validation_sample_count
            for predictor in predictors
        ],
        "baseline_comparison": {
            "reference": _evaluation_dict(comparison.reference),
            "candidate": _evaluation_dict(comparison.candidate),
            "mae_delta": comparison.mae_delta,
            "rmse_delta": comparison.rmse_delta,
            "promotion_decision": comparison.promotion_decision,
        },
        "model_packages": [
            {
                "model_version": package.model_version,
                "algorithm": package.predictor.estimator.algorithm.value,
                "artifact_sha256": package.artifact_sha256,
            }
            for package in packages
        ],
        "source_export": {
            "manifest_sha256": dataset_payload["source_manifest_sha256"],
            "event_history_sha256": dataset_payload["source_event_history_sha256"],
            "exports": [list(pair) for pair in dataset.source_export_hashes],
            "profile_sha256": profile_sha256,
            "source_revision": args.source_revision,
        },
        "m2_binding_ready": True,
        "m2_binding_gaps": [],
        "nominal_work_profile_id": profile["profile_id"],
        "nominal_work_profile_sha256": profile_sha256,
        "mlflow_recording": "PENDING" if tracker is not None else "NOT_CONFIGURED",
        "registry_registration": "NOT_REQUESTED",
        "provenance_class": "SYNTHETIC",
        "oracle_data_included": False,
        "final_partition_accessed": False,
        "performance_claim": "NO_GENERALIZATION_CLAIM_SINGLE_TEST_GROUP",
        "promotion_decision": "NOT_MADE_BY_TRAINING_OR_EVALUATION",
    }

    def write_json(name: str, value: Any) -> None:
        (output_dir / name).write_text(
            json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )

    write_json("dataset.json", dataset_payload)
    write_json("split-manifest.json", split_payload)
    write_json("training-report.json", report)
    package_payloads: list[tuple[str, dict[str, Any]]] = []
    for package in packages:
        package_payload = json.loads(package.to_json())
        package_path = (
            f"model-package-{package.predictor.estimator.algorithm.value.lower()}.json"
        )
        package_payloads.append((package_path, package_payload))
        write_json(
            package_path,
            package_payload,
        )
    if tracker is not None:
        tracker.log_m2_training(
            dataset=dataset,
            packages=packages,
            report=report,
            dataset_artifact=dataset_payload,
            split_artifact=split_payload,
            source_manifest_bytes=source_manifest_bytes,
            source_event_history_bytes=source_event_history_bytes,
            experiment_id=experiment_id,
            run_id=training_run_id,
            model_version=model_version,
        )
        report["mlflow_recording"] = "RECORDED"
        if args.mlflow_register_candidates:
            try:
                registrations = tracker.register_m2_candidates(
                    packages=packages,
                    report=report,
                    experiment_id=experiment_id,
                    run_id=training_run_id,
                    registry_name_prefix=args.mlflow_registry_name_prefix,
                    source_manifest_sha256=source_manifest_sha256,
                    source_event_sha256=source_event_sha256,
                    nominal_work_profile_sha256=profile_sha256,
                )
                tracker.record_m2_registry_registration(
                    experiment_id=experiment_id,
                    run_id=training_run_id,
                    registrations=registrations,
                )
            except Exception as error:
                report["registry_registration"] = "FAILED_OR_PARTIAL"
                report["registry_registration_error"] = type(error).__name__
                write_json("training-report.json", report)
                raise
            report["registry_registration"] = "CANDIDATE_VERSIONS_REGISTERED"
            report["registered_model_versions"] = list(registrations)
        write_json("training-report.json", report)
    (output_dir / "README.md").write_text(
        "# M2 v3 history preparation and baseline run\n\n"
        "This is a reproducible synthetic-simulator research run over the four-run "
        "authenticated Core-reference export. It is not factory performance evidence. "
        "The single held-out TEST lot and absent due-date labels do not support generalization, "
        "tardiness, or model-acceptance claims. "
        + (
            "MLflow lineage was recorded and read back. "
            if tracker is not None
            else "MLflow recording was not configured. "
        )
        + (
            "Candidate ModelVersions were registered without stage, alias, promotion, or deployment. "
            if report["registry_registration"] == "CANDIDATE_VERSIONS_REGISTERED"
            else "No ModelVersion registration was requested. "
        )
        + "FINAL and Oracle data were not accessed.\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {"dataset_version": dataset.dataset_version, "output_dir": str(output_dir)}
        )
    )
    return 0


def _with_heavy_admission(fn):
    import importlib.util as _ilu
    from pathlib import Path

    pf = Path("/usr/local/libexec/resource_preflight.py")
    if pf.is_file():
        spec = _ilu.spec_from_file_location("cap_resource_preflight", str(pf))
        if spec and spec.loader:
            mod = _ilu.module_from_spec(spec)
            spec.loader.exec_module(mod)
            with mod.heavy_workload_admission(
                label=Path(__file__).stem, timeout_seconds=60.0
            ):
                return fn()
    return fn()


if __name__ == "__main__":
    raise SystemExit(_with_heavy_admission(main))
