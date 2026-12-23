"""Executable non-FINAL DEV/CAL baseline runners for WP-RES-001 / DEP-124."""

from __future__ import annotations

import hashlib
import json
import random
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .governance import GovernanceError
from .runner import ExecutionPlan


def _partition_seed_subset(partition: str, seeds: Sequence[int]) -> tuple[int, ...]:
    ordered = tuple(seeds)
    if partition == "DEVELOPMENT":
        return ordered[:-1] if len(ordered) > 1 else ordered
    if partition == "CALIBRATION":
        return (ordered[-1],)
    raise GovernanceError(
        f"DEV/CAL baseline executor rejects protected partition: {partition}"
    )


def _write_metrics_artifact(
    run_dir: Path, payload: Mapping[str, Any]
) -> tuple[str, int, str]:
    artifact_name = "baseline-metrics.json"
    artifact = run_dir / artifact_name
    encoded = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
    with artifact.open("xb") as handle:
        handle.write(encoded)
    return artifact_name, len(encoded), hashlib.sha256(encoded).hexdigest()


def run_scheduler_dispatch_baselines(
    plan: ExecutionPlan,
    _definition: Any,
    run_dir: Path,
) -> Mapping[str, Any]:
    """Execute SCH-B1..SCH-B5 on deterministic DEV/CAL synthetic queues."""
    from manufacturing_scheduler.baselines import get_baseline
    from manufacturing_scheduler.models import DispatchContext, DispatchJob
    from manufacturing_scheduler.policies import POLICIES

    selected_seeds = _partition_seed_subset(plan.partition, plan.seeds)
    per_policy: dict[str, dict[str, Any]] = {}

    for policy_id in ("SCH-B1", "SCH-B2", "SCH-B3", "SCH-B4", "SCH-B5"):
        defn = get_baseline(policy_id)
        policy = POLICIES[policy_id]
        flow_ticks: list[int] = []
        tardiness_ticks: list[int] = []
        makespans: list[int] = []
        on_time = 0
        total_jobs = 0

        for seed in selected_seeds:
            rng = random.Random(seed)
            jobs: list[DispatchJob] = []
            for idx in range(12):
                release = idx * 4 + rng.randint(0, 3)
                op_ticks = 6 + rng.randint(2, 14)
                rem_ticks = op_ticks + rng.randint(0, 20)
                due = release + rem_ticks + rng.randint(8, 28)
                jobs.append(
                    DispatchJob(
                        job_id=f"SYN-{seed}-{idx:02d}",
                        queue_entry_tick=release,
                        due_tick=due,
                        operation_ticks=op_ticks,
                        remaining_route_ticks=rem_ticks,
                        tick_unit="us",
                    )
                )

            remaining = list(jobs)
            now = 0
            while remaining:
                ctx = DispatchContext(
                    now=now, tick_unit="us", candidates=tuple(remaining)
                )
                decision = policy.select(ctx)
                if decision.selected_job_id is None:
                    now = min(j.queue_entry_tick for j in remaining)
                    continue
                chosen_job = next(
                    j for j in remaining if j.job_id == decision.selected_job_id
                )
                remaining.remove(chosen_job)
                finish = now + chosen_job.operation_ticks
                flow_ticks.append(finish - chosen_job.queue_entry_tick)
                tardy = max(0, finish - chosen_job.due_tick)
                tardiness_ticks.append(tardy)
                if tardy == 0:
                    on_time += 1
                total_jobs += 1
                now = finish
            makespans.append(now)

        per_policy[policy_id] = {
            "name": policy.name,
            "version": policy.version,
            "comparator_class": defn.comparator_class,
            "jobs_dispatched": total_jobs,
            "on_time_rate": round(on_time / total_jobs, 6),
            "mean_flow_ticks": round(sum(flow_ticks) / total_jobs, 6),
            "mean_tardiness_ticks": round(sum(tardiness_ticks) / total_jobs, 6),
            "max_tardiness_ticks": max(tardiness_ticks),
            "mean_makespan_ticks": round(sum(makespans) / len(makespans), 6),
        }

    fifo = per_policy["SCH-B1"]
    payload = {
        "schema": "cap.baseline-metrics/v1",
        "baseline_definition_id": "SCH-B1..SCH-B5",
        "baseline_definition_version": "1.0.0",
        "partition": plan.partition,
        "seeds_executed": list(selected_seeds),
        "policies": per_policy,
    }
    name, size, digest = _write_metrics_artifact(run_dir, payload)
    return {
        "dry_run": False,
        "baseline_definition_id": "SCH-B1..SCH-B5",
        "baseline_definition_version": "1.0.0",
        "baseline_category": "BASELINE",
        "comparator_class": "BC-2 Operational Baseline / BC-3 Strong Baseline",
        "seeds_executed": list(selected_seeds),
        "metric_results": {
            "fifo_mean_tardiness_ticks": fifo["mean_tardiness_ticks"],
            "fifo_on_time_rate": fifo["on_time_rate"],
            "spt_mean_flow_ticks": per_policy["SCH-B4"]["mean_flow_ticks"],
            "edd_max_tardiness_ticks": per_policy["SCH-B2"]["max_tardiness_ticks"],
            "policies_evaluated": len(per_policy),
        },
        "tokens_used": 0,
        "api_spend_usd": 0.0,
        "evidence_refs": [{"path": name, "sha256": digest, "bytes": size}],
        "metrics_sha256": digest,
        "artifact_files": [name],
    }


def run_ai_triage_baseline(
    plan: ExecutionPlan,
    _definition: Any,
    run_dir: Path,
) -> Mapping[str, Any]:
    """Execute DeterministicTriageBaseline on deterministic DEV/CAL cases."""
    from ai_intelligence.baseline import (
        DETERMINISTIC_TRIAGE_VERSION,
        DeterministicTriageBaseline,
        TriageObservation,
        TriageRequest,
        TriageSignal,
        TriageStatus,
    )

    selected_seeds = _partition_seed_subset(plan.partition, plan.seeds)
    triage = DeterministicTriageBaseline()
    correct = 0
    total = 0
    anomaly_true = 0
    anomaly_hit = 0
    abstained = 0

    for seed in selected_seeds:
        cases = (
            (
                (TriageObservation(f"ev-{seed}-a", TriageSignal.ANOMALOUS),),
                TriageStatus.REVIEW_REQUIRED,
            ),
            (
                (
                    TriageObservation(f"ev-{seed}-b", TriageSignal.NORMAL),
                    TriageObservation(f"ev-{seed}-c", TriageSignal.NORMAL),
                ),
                TriageStatus.NO_ANOMALY_OBSERVED,
            ),
            (
                (TriageObservation(f"ev-{seed}-d", TriageSignal.UNKNOWN),),
                TriageStatus.INSUFFICIENT_EVIDENCE,
            ),
            (
                (
                    TriageObservation(f"ev-{seed}-e", TriageSignal.ANOMALOUS),
                    TriageObservation(f"ev-{seed}-f", TriageSignal.NORMAL),
                ),
                TriageStatus.REVIEW_REQUIRED,
            ),
        )
        for idx, (obs, expected) in enumerate(cases):
            res = triage.evaluate(
                TriageRequest(
                    case_id=f"TRIAGE-{plan.partition}-{seed}-{idx}",
                    observations=obs,
                )
            )
            total += 1
            if res.status is expected:
                correct += 1
            if expected is TriageStatus.REVIEW_REQUIRED:
                anomaly_true += 1
                if res.status is TriageStatus.REVIEW_REQUIRED:
                    anomaly_hit += 1
            if res.status is TriageStatus.INSUFFICIENT_EVIDENCE:
                abstained += 1

    metrics = {
        "case_count": total,
        "classification_accuracy": round(correct / total, 6),
        "anomaly_recall": round(anomaly_hit / anomaly_true, 6),
        "abstain_rate": round(abstained / total, 6),
    }
    payload = {
        "schema": "cap.baseline-metrics/v1",
        "baseline_definition_id": "AI-TRIAGE-B1",
        "baseline_definition_version": DETERMINISTIC_TRIAGE_VERSION,
        "partition": plan.partition,
        "seeds_executed": list(selected_seeds),
        "metrics": metrics,
    }
    name, size, digest = _write_metrics_artifact(run_dir, payload)
    return {
        "dry_run": False,
        "baseline_definition_id": "AI-TRIAGE-B1",
        "baseline_definition_version": DETERMINISTIC_TRIAGE_VERSION,
        "baseline_category": "BASELINE",
        "comparator_class": "Non-LLM Deterministic Comparator",
        "seeds_executed": list(selected_seeds),
        "metric_results": metrics,
        "tokens_used": 0,
        "api_spend_usd": 0.0,
        "evidence_refs": [{"path": name, "sha256": digest, "bytes": size}],
        "metrics_sha256": digest,
        "artifact_files": [name],
    }


def run_m1_history_baselines(
    plan: ExecutionPlan,
    _definition: Any,
    run_dir: Path,
) -> Mapping[str, Any]:
    """Execute synthetic M1 prior and logistic baselines strictly on DEV/CAL splits."""
    from ai_intelligence.predictive.dataset import Partition
    from ai_intelligence.predictive.m1 import (
        calibrate_on_validation,
        evaluate_on_partition,
        fit_historical_prior,
        fit_logistic_baseline,
    )
    from ai_intelligence.predictive.m1_history import build_m1_dataset
    from manufacturing_simulator.scenario_library import (
        SCENARIO_REGISTRY,
        SEED_SET_REGISTRY,
        export_jsonl,
        export_operational_history_v2,
    )
    from manufacturing_simulator.serialization import canonical_bytes

    if plan.partition not in {"DEVELOPMENT", "CALIBRATION"}:
        raise GovernanceError(f"M1 baseline forbids partition {plan.partition}")

    scenario = SCENARIO_REGISTRY.get("synthetic-rework", "1.0.0")
    seed_set = SEED_SET_REGISTRY.get("operational-development", "1.0.0")
    bundle = export_operational_history_v2(scenario, seed_set)
    eval_partition = (
        Partition.TRAIN if plan.partition == "DEVELOPMENT" else Partition.VALIDATION
    )

    with tempfile.TemporaryDirectory(prefix="m1-baseline-") as tmp_export:
        export_dir = Path(tmp_export)
        manifest_obj = {k: v for k, v in bundle.items() if k != "records"}
        (export_dir / "events.jsonl").write_bytes(export_jsonl(bundle))
        (export_dir / "manifest.json").write_bytes(
            canonical_bytes(manifest_obj) + b"\n"
        )
        dataset = build_m1_dataset(export_dir)
        manifest = json.loads(
            (export_dir / "manifest.json").read_text(encoding="utf-8")
        )

        horizon_metrics: dict[str, Any] = {}
        for target in dataset.targets:
            prior = calibrate_on_validation(
                fit_historical_prior(dataset, target),
                dataset,
                "m1-sim-isotonic-1",
            )
            logistic = calibrate_on_validation(
                fit_logistic_baseline(dataset, target, dataset.feature_names()),
                dataset,
                "m1-sim-isotonic-1",
            )
            prior_eval = evaluate_on_partition(
                prior,
                dataset,
                partition=eval_partition,
                decision_threshold=0.5,
                max_false_alarms_per_exposure_unit=0.2,
            )
            log_eval = evaluate_on_partition(
                logistic,
                dataset,
                partition=eval_partition,
                decision_threshold=0.5,
                max_false_alarms_per_exposure_unit=0.2,
            )
            horizon_metrics[str(target)] = {
                "sample_count": prior_eval.sample_count,
                "positive_count": prior_eval.positive_count,
                "negative_count": prior_eval.negative_count,
                "prior_brier": round(prior_eval.brier_score, 6),
                "logistic_brier": round(log_eval.brier_score, 6),
                "prior_pr_auc": (
                    None if prior_eval.pr_auc is None else round(prior_eval.pr_auc, 6)
                ),
                "logistic_pr_auc": (
                    None if log_eval.pr_auc is None else round(log_eval.pr_auc, 6)
                ),
                "logistic_ece": round(log_eval.calibration_error, 6),
            }

    first_h = str(dataset.targets[0])
    payload = {
        "schema": "cap.baseline-metrics/v1",
        "baseline_definition_id": "ML-M1-PRIOR-LOGISTIC-V1",
        "baseline_definition_version": "1.0.0",
        "partition": plan.partition,
        "m1_split_evaluated": eval_partition.value,
        "dataset_version": dataset.dataset_version,
        "split_manifest_id": dataset.split_manifest.split_id,
        "source_event_history_sha256": manifest["event_history_sha256"],
        "oracle_data_included": False,
        "final_partition_accessed": False,
        "horizons": horizon_metrics,
    }
    name, size, digest = _write_metrics_artifact(run_dir, payload)
    return {
        "dry_run": False,
        "baseline_definition_id": "ML-M1-PRIOR-LOGISTIC-V1",
        "baseline_definition_version": "1.0.0",
        "baseline_category": "BASELINE",
        "comparator_class": "Historical Prior & Logistic Baseline",
        "seeds_executed": list(seed_set.seeds),
        "metric_results": {
            "sample_count": horizon_metrics[first_h]["sample_count"],
            "prior_brier_h10": horizon_metrics[first_h]["prior_brier"],
            "logistic_brier_h10": horizon_metrics[first_h]["logistic_brier"],
            "logistic_ece_h10": horizon_metrics[first_h]["logistic_ece"],
        },
        "tokens_used": 0,
        "api_spend_usd": 0.0,
        "evidence_refs": [{"path": name, "sha256": digest, "bytes": size}],
        "metrics_sha256": digest,
        "artifact_files": [name],
    }


from .rca_vision_baselines import (  # noqa: E402,F401
    VisionEvalCase,
    evaluate_rca_b1_exposure,
    evaluate_vision_f2_baseline,
)
