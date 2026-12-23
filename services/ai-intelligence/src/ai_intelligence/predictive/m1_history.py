"""Build a leakage-safe M1 dataset from the versioned Simulator history export.

This adapter accepts only the synthetic v2 operational-history format. It keeps the
Simulator run and revision lineage intact, uses observed operation history as features,
and treats future equipment failures only as labels. Core references may remain
UNBOUND for this equipment-only M1 task; they are required for M2/M3 joins.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .dataset import (
    FeatureOrigin,
    FeatureValue,
    M1DataError,
    M1Dataset,
    M1Example,
    M1Outcome,
    M1SourceRun,
    M1Target,
    M1TargetKind,
    Partition,
    SplitManifest,
)
from .m1 import (
    M1BaselineComparison,
    M1Estimator,
    M1Evaluation,
    calibrate_on_cal,
    calibrate_on_validation,
    compare_baselines,
    evaluate_on_partition,
    fit_historical_prior,
    fit_logistic_baseline,
)
from .model_package import M1ModelPackage, build_m1_model_package

_SCHEMA = "simulator.operational-history-export.v2"
_FEATURE_WINDOW_TICKS = 50
_HORIZONS_TICKS = {"short": 10, "medium": 30, "long": 60}
_HORIZON_ID_TICKS = {
    f"m1-failure-{name}-{duration}us-v1": duration
    for name, duration in _HORIZONS_TICKS.items()
}
_LABEL_VERSION = "M1-SIM-FAILURE-LABEL-1"
_FEATURE_VERSION = "M1-SIM-OBSERVED-FEATURES-1"
_BASE = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class M1HistoryTraining:
    dataset: M1Dataset
    baselines: tuple[M1Estimator, ...]
    candidates: tuple[M1Estimator, ...]
    comparisons: tuple[M1BaselineComparison, ...]
    calibration_evaluations: tuple[M1Evaluation, ...]
    model_package: M1ModelPackage


def calibration_evaluation_record(evaluation: M1Evaluation) -> dict[str, Any]:
    """Serialize validation-fit calibration diagnostics without implying holdout.

    The calibrator was fitted on this same validation partition. These values
    support DEV/CAL diagnosis and must not be treated as unbiased estimates or a
    promotion result.
    """
    if evaluation.partition is not Partition.VALIDATION:
        raise M1DataError("calibration diagnostics must use VALIDATION")
    return {
        "scope": "VALIDATION_CALIBRATION_ONLY",
        "target_key": evaluation.target_key,
        "algorithm": evaluation.algorithm.value,
        "dataset_version": evaluation.dataset_version,
        "split_manifest_id": evaluation.split_manifest_id,
        "partition": evaluation.partition.value,
        "sample_count": evaluation.sample_count,
        "positive_count": evaluation.positive_count,
        "negative_count": evaluation.negative_count,
        "censored_count": evaluation.censored_count,
        "pr_auc": evaluation.pr_auc,
        "brier_score": evaluation.brier_score,
        "calibration_error": evaluation.calibration_error,
        "calibration_curve": [
            {
                "predicted_probability": point.predicted_probability,
                "observed_event_rate": point.observed_event_rate,
                "sample_count": point.sample_count,
            }
            for point in evaluation.calibration_curve
        ],
        "precision": evaluation.precision,
        "recall": evaluation.recall,
        "recall_at_false_alarm_rate_limit": evaluation.recall_at_false_alarm_rate_limit,
        "max_false_alarms_per_exposure_unit": evaluation.max_false_alarms_per_exposure_unit,
        "exposure_unit": evaluation.exposure_unit,
        "false_alarms_per_exposure_unit": evaluation.false_alarms_per_exposure_unit,
        "mean_detected_event_lead_time_seconds": evaluation.mean_detected_event_lead_time_seconds,
    }


def _read_document(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise M1DataError("Simulator export is unreadable") from error
    if not isinstance(value, dict):
        raise M1DataError("Simulator export document must be an object")
    return value


def build_m1_dataset(
    export_dir: Path,
    *,
    split_id: str = "m1-simulator-seed-split-v1",
    seed_partitions: dict[int, Partition] | None = None,
    split_version: str = "1",
) -> M1Dataset:
    """Verify an immutable v2 export and map its observed event stream to M1 rows.

    Splits are assigned at whole-run seed group level. No equipment or event from a
    seed can cross TRAIN/VALIDATION/TEST. FINAL is intentionally never assigned by
    this development builder.
    """
    manifest = _read_document(export_dir / "manifest.json")
    if (
        manifest.get("schema_version") != _SCHEMA
        or manifest.get("provenance_class") != "SYNTHETIC"
        or manifest.get("oracle_data_included") is not False
    ):
        raise M1DataError("M1 requires an Oracle-free synthetic Simulator v2 export")
    event_path = export_dir / "events.jsonl"
    try:
        raw_lines = event_path.read_bytes().splitlines(keepends=True)
    except OSError as error:
        raise M1DataError("Simulator event history is unreadable") from error
    if hashlib.sha256(b"".join(raw_lines)).hexdigest() != manifest.get(
        "event_history_sha256"
    ):
        raise M1DataError("Simulator event history digest does not match manifest")
    runs = manifest.get("runs")
    if not isinstance(runs, list) or not runs:
        raise M1DataError("Simulator export must declare run provenance")
    run_by_id: dict[str, dict[str, Any]] = {}
    for run in runs:
        if not isinstance(run, dict):
            raise M1DataError("Simulator run provenance is malformed")
        run_id = run.get("simulation_run_id")
        if not isinstance(run_id, str) or not run_id:
            raise M1DataError("Simulator run identity is missing")
        if run_id in run_by_id:
            raise M1DataError("Simulator run identity is duplicated")
        if run.get("simulation_time", {}).get("unit") != "us":
            raise M1DataError("M1 horizon contract requires the declared us time unit")
        run_by_id[run_id] = run

    rows_by_run: dict[str, list[tuple[dict[str, Any], bytes]]] = defaultdict(list)
    for raw_line in raw_lines:
        try:
            record = json.loads(raw_line)
        except (UnicodeError, json.JSONDecodeError) as error:
            raise M1DataError(
                "Simulator event history contains malformed JSON"
            ) from error
        if not isinstance(record, dict):
            raise M1DataError("Simulator event record must be an object")
        run_id = record.get("simulation_run_id")
        if not isinstance(run_id, str):
            raise M1DataError("event run identity is malformed")
        run = run_by_id.get(run_id)
        if run is None:
            raise M1DataError("event run identity is absent from its manifest")
        simulation_time = record.get("simulation_time")
        if not isinstance(simulation_time, dict) or simulation_time.get("unit") != "us":
            raise M1DataError("event simulation time is malformed")
        tick = simulation_time.get("tick")
        if isinstance(tick, bool) or not isinstance(tick, int) or tick < 0:
            raise M1DataError("event simulation tick is malformed")
        if (
            record.get("world_id") != run.get("world_id")
            or record.get("scenario_revision_sha256")
            != run.get("scenario_revision_sha256")
            or record.get("seed") != run.get("seed")
        ):
            raise M1DataError("event provenance does not match its exact run")
        rows_by_run[run_id].append((record, raw_line))
    for run_id, run in run_by_id.items():
        items = rows_by_run.get(run_id, [])
        if len(items) != run.get("event_count") or hashlib.sha256(
            b"".join(line for _, line in items)
        ).hexdigest() != run.get("event_history_sha256"):
            raise M1DataError("run event history does not match its manifest")

    all_seeds = {run["seed"] for run in runs}
    if any(isinstance(seed, bool) or not isinstance(seed, int) for seed in all_seeds):
        raise M1DataError("run seed identity is malformed")
    if seed_partitions is None:
        ordered = sorted(all_seeds)
        minimum_seeds = 5 if split_version == "2" else 4
        if len(ordered) < minimum_seeds:
            raise M1DataError("M1 development split requires four independent seeds")
        seed_partitions = {
            seed: (
                Partition.TRAIN
                if index < len(ordered) - (3 if split_version == "2" else 2)
                else Partition.VALIDATION
                if index == len(ordered) - (3 if split_version == "2" else 2)
                else Partition.CAL
                if split_version == "2" and index == len(ordered) - 2
                else Partition.TEST
            )
            for index, seed in enumerate(ordered)
        }
    if set(seed_partitions) != all_seeds or any(
        Partition(partition) is Partition.FINAL
        for partition in seed_partitions.values()
    ):
        raise M1DataError("seed split must cover every run and keep FINAL sealed")
    required_partitions = {Partition.TRAIN, Partition.VALIDATION, Partition.TEST}
    if split_version == "2":
        required_partitions.add(Partition.CAL)
    if split_version not in {"1", "2"}:
        raise M1DataError("unsupported M1 SplitManifest version")
    if not required_partitions.issubset(
        {Partition(partition) for partition in seed_partitions.values()}
    ):
        raise M1DataError("M1 development split requires TRAIN, VALIDATION and TEST")

    assignments: dict[str, Partition] = {}
    for run in runs:
        group_id = f"{run['scenario_id']}@{run['scenario_version']}/seed-{run['seed']}"
        partition = Partition(seed_partitions[run["seed"]])
        prior = assignments.setdefault(group_id, partition)
        if prior is not partition:
            raise M1DataError("a seed group cannot cross dataset partitions")
    split = SplitManifest.build(split_id, split_version, assignments)
    targets = tuple(
        M1Target(
            M1TargetKind.FAILURE_WITHIN_HORIZON,
            f"m1-failure-{name}-{duration}us-v1",
            _LABEL_VERSION,
        )
        for name, duration in _HORIZONS_TICKS.items()
    )

    examples: list[M1Example] = []
    for run_id, run in run_by_id.items():
        records = [item[0] for item in rows_by_run[run_id]]
        by_machine: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for record in records:
            event = record.get("event")
            if not isinstance(event, dict):
                raise M1DataError("event payload is malformed")
            attrs = event.get("attributes")
            if not isinstance(attrs, dict):
                continue
            machine = attrs.get("machine_id")
            if not isinstance(machine, str) or not machine:
                continue
            kind = event.get("kind")
            tick = record["simulation_time"]["tick"]
            if kind in {
                "DISPATCH_STARTED",
                "PROCESS_COMPLETED",
                "EQUIPMENT_FAILED",
                "EQUIPMENT_REPAIRED",
            }:
                by_machine[machine].append((tick, kind))
        for machine, history in by_machine.items():
            history.sort()
            failures = [tick for tick, kind in history if kind == "EQUIPMENT_FAILED"]
            repairs = [tick for tick, kind in history if kind == "EQUIPMENT_REPAIRED"]
            opportunities = [
                (tick, kind)
                for tick, kind in history
                if kind in {"DISPATCH_STARTED", "PROCESS_COMPLETED"}
            ]
            run_horizon = run["simulation_time"]["horizon_tick"]
            for index, (tick, _kind) in enumerate(opportunities):
                last_failure = max(
                    (value for value in failures if value <= tick), default=-1
                )
                last_repair = max(
                    (value for value in repairs if value <= tick), default=-1
                )
                if last_failure > last_repair:
                    continue
                window = [
                    (seen_tick, seen_kind)
                    for seen_tick, seen_kind in history
                    if tick - _FEATURE_WINDOW_TICKS <= seen_tick <= tick
                    and seen_kind
                    in {"DISPATCH_STARTED", "PROCESS_COMPLETED", "EQUIPMENT_REPAIRED"}
                ]
                dispatches = sum(kind == "DISPATCH_STARTED" for _, kind in window)
                completions = sum(kind == "PROCESS_COMPLETED" for _, kind in window)
                repairs_seen = sum(kind == "EQUIPMENT_REPAIRED" for _, kind in window)
                features = {
                    "dispatch_starts_50us": FeatureValue(
                        float(dispatches),
                        _BASE + timedelta(microseconds=tick),
                        FeatureOrigin.DERIVED_OBSERVED,
                        (
                            "simulator.operational-history-export.v2:event.DISPATCH_STARTED",
                        ),
                    ),
                    "process_completions_50us": FeatureValue(
                        float(completions),
                        _BASE + timedelta(microseconds=tick),
                        FeatureOrigin.DERIVED_OBSERVED,
                        (
                            "simulator.operational-history-export.v2:event.PROCESS_COMPLETED",
                        ),
                    ),
                    "repairs_50us": FeatureValue(
                        float(repairs_seen),
                        _BASE + timedelta(microseconds=tick),
                        FeatureOrigin.DERIVED_OBSERVED,
                        (
                            "simulator.operational-history-export.v2:event.EQUIPMENT_REPAIRED",
                        ),
                    ),
                    "time_since_repair_us": FeatureValue(
                        float(tick - last_repair if last_repair >= 0 else tick + 1),
                        _BASE + timedelta(microseconds=tick),
                        FeatureOrigin.DERIVED_OBSERVED,
                        (
                            "simulator.operational-history-export.v2:event.EQUIPMENT_REPAIRED",
                        ),
                    ),
                }
                outcomes: dict[str, M1Outcome] = {}
                for target in targets:
                    horizon = _HORIZON_ID_TICKS[target.horizon_id]
                    next_failure = next(
                        (value for value in failures if tick < value <= tick + horizon),
                        None,
                    )
                    if next_failure is not None:
                        outcome = M1Outcome(
                            True, _BASE + timedelta(microseconds=next_failure)
                        )
                    elif tick + horizon <= run_horizon:
                        outcome = M1Outcome(False)
                    else:
                        outcome = M1Outcome(None)
                    outcomes[target.key] = outcome
                group_id = (
                    f"{run['scenario_id']}@{run['scenario_version']}/seed-{run['seed']}"
                )
                sample_material = f"{run_id}|{machine}|{tick}|{index}".encode()
                sample_id = "m1:" + hashlib.sha256(sample_material).hexdigest()
                examples.append(
                    M1Example(
                        sample_id=sample_id,
                        machine_id=f"simulator:{machine}",
                        split_group_id=group_id,
                        prediction_time=_BASE + timedelta(microseconds=tick),
                        feature_cutoff_time=_BASE + timedelta(microseconds=tick),
                        features=features,
                        outcomes=outcomes,
                        operational_exposure=1.0,
                        exposure_unit="simulated_prediction_opportunity",
                    )
                )
    if not examples:
        raise M1DataError(
            "verified Simulator history contains no equipment opportunities"
        )
    dataset_material = (
        str(manifest["event_history_sha256"])
        + split.manifest_sha256
        + _FEATURE_VERSION
        + _LABEL_VERSION
    ).encode()
    version = "m1-sim:" + hashlib.sha256(dataset_material).hexdigest()
    return M1Dataset(
        dataset_version=version,
        feature_set_version=_FEATURE_VERSION,
        label_definition_version=_LABEL_VERSION,
        targets=targets,
        split_manifest=split,
        examples=tuple(examples),
        source_runs=tuple(
            M1SourceRun(
                scenario_id=run["scenario_id"],
                scenario_version=run["scenario_version"],
                seed_set_id=manifest["seed_set"]["seed_set_id"],
                seed_set_version=manifest["seed_set"]["seed_set_version"],
                seed=run["seed"],
                world_id=run["world_id"],
                simulator_version=run["simulator_version"],
                scenario_revision_sha256=run["scenario_revision_sha256"],
                simulation_run_id=run["simulation_run_id"],
                event_history_sha256=run["event_history_sha256"],
                simulation_time_unit=run["simulation_time"]["unit"],
                event_count=run["event_count"],
            )
            for run in runs
        ),
    )


def train_m1_from_history(
    export_dir: Path,
    *,
    code_revision: str,
    training_run_id: str,
    model_version: str,
    artifact_ref: str,
    split_version: str = "1",
) -> M1HistoryTraining:
    """Repeatably fit the prior baseline and logistic candidate per M1 horizon."""
    dataset = build_m1_dataset(export_dir, split_version=split_version)
    calibrate = calibrate_on_cal if split_version == "2" else calibrate_on_validation
    calibration_partition = (
        Partition.CAL if split_version == "2" else Partition.VALIDATION
    )
    baselines: list[M1Estimator] = []
    candidates: list[M1Estimator] = []
    comparisons: list[M1BaselineComparison] = []
    calibration_evaluations: list[M1Evaluation] = []
    for target in dataset.targets:
        baseline = calibrate(
            fit_historical_prior(dataset, target), dataset, "m1-sim-isotonic-1"
        )
        candidate = calibrate(
            fit_logistic_baseline(dataset, target, dataset.feature_names()),
            dataset,
            "m1-sim-isotonic-1",
        )
        baselines.append(baseline)
        candidates.append(candidate)
        comparisons.append(
            compare_baselines(
                baseline,
                candidate,
                dataset,
                decision_threshold=0.5,
                max_false_alarms_per_exposure_unit=0.2,
            )
        )
        # Calibration-set diagnostics are not an independent performance estimate.
        # The v1 exception fits VALIDATION; v2 fits the disjoint CAL partition.
        calibration_evaluations.extend(
            evaluate_on_partition(
                estimator,
                dataset,
                partition=calibration_partition,
                decision_threshold=0.5,
                max_false_alarms_per_exposure_unit=0.2,
            )
            for estimator in (baseline, candidate)
        )
    package = build_m1_model_package(
        tuple(candidates),
        dataset,
        model_version=model_version,
        training_run_id=training_run_id,
        calibration_version="m1-sim-isotonic-1",
        prediction_schema_version="m1-risk-estimate.v1",
        code_revision=code_revision,
        model_artifact_ref=artifact_ref,
    )
    return M1HistoryTraining(
        dataset,
        tuple(baselines),
        tuple(candidates),
        tuple(comparisons),
        tuple(calibration_evaluations),
        package,
    )
