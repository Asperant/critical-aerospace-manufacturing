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


def run_m2_history_baselines(
    plan: ExecutionPlan,
    _definition: Any,
    run_dir: Path,
) -> Mapping[str, Any]:
    """Execute synthetic M2 remaining-work baselines strictly on DEV/CAL splits."""
    from ai_intelligence.predictive.m2 import (
        M2Dataset,
        M2Example,
        M2Feature,
        M2FeatureOrigin,
        M2IntervalCalibrator,
        M2Outcome,
        M2Partition,
        M2Predictor,
        M2SplitManifest,
        M2Target,
        evaluate_m2,
        fit_historical_route_family_mean,
        fit_nominal_remaining_work,
    )

    if plan.partition not in {"DEVELOPMENT", "CALIBRATION"}:
        raise GovernanceError(f"M2 baseline forbids partition {plan.partition}")

    def _ex(sample_id: str, group: str, remaining: int, workload: float) -> M2Example:
        return M2Example(
            sample_id=sample_id,
            lot_id=f"lot-{group}",
            simulation_run_id=f"run-{group}",
            prediction_time=100,
            feature_cutoff_time=100,
            simulation_time_unit="sim_tick",
            route_position="finish-cnc",
            product_family="turbine-disc",
            nominal_remaining_work=M2Feature(
                value=float(max(0, remaining - 2)),
                observed_at=95,
                origin=M2FeatureOrigin.DERIVED_OBSERVED,
                derivation_lineage=("route-revision:1", "nominal-duration-table:1"),
            ),
            due_date=115,
            due_date_known_at=90,
            features={
                "workload": M2Feature(
                    value=workload,
                    observed_at=99,
                    origin=M2FeatureOrigin.OBSERVED_OPERATIONAL,
                )
            },
            outcome=M2Outcome(100 + remaining),
        )

    offset = 0 if plan.partition == "DEVELOPMENT" else 2
    rows = (
        _ex("train-1", "train-1", 8, 1.0),
        _ex("train-2", "train-2", 10, 2.0),
        _ex("train-3", "train-3", 12, 3.0),
        _ex("train-4", "train-4", 14, 4.0),
        _ex("val-1", "val-1", 9 + offset, 1.5),
        _ex("val-2", "val-2", 13 + offset, 3.5),
        _ex("cal-1", "cal-1", 10 + offset, 2.0),
        _ex("cal-2", "cal-2", 12 + offset, 3.0),
        _ex("test-1", "test-1", 8 + offset, 1.0),
        _ex("test-2", "test-2", 12 + offset, 2.5),
        _ex("test-3", "test-3", 16 + offset, 4.0),
    )
    assignments = {
        row.split_group_id: (
            M2Partition.TRAIN
            if row.sample_id.startswith("train-")
            else M2Partition.VALIDATION
            if row.sample_id.startswith("val-")
            else M2Partition.CAL
            if row.sample_id.startswith("cal-")
            else M2Partition.TEST
        )
        for row in rows
    }
    dataset = M2Dataset(
        dataset_version=f"m2-baseline-{plan.partition.lower()}-v1",
        feature_set_version="m2-features-v1",
        target=M2Target("remaining-cycle-time-v1"),
        split_manifest=M2SplitManifest.build(
            f"m2-baseline-split-{plan.partition.lower()}", "1", assignments
        ),
        examples=rows,
    )

    b0_est = fit_nominal_remaining_work(dataset)
    b0 = M2Predictor(
        b0_est,
        M2IntervalCalibrator.fit(
            b0_est,
            dataset,
            coverage_level=0.8,
            version="b0-cal-v1",
        ),
    )
    b1_est = fit_historical_route_family_mean(dataset)
    b1 = M2Predictor(
        b1_est,
        M2IntervalCalibrator.fit(
            b1_est,
            dataset,
            coverage_level=0.8,
            version="b1-cal-v1",
        ),
    )
    b0_eval = evaluate_m2(b0, dataset)
    b1_eval = evaluate_m2(b1, dataset)

    payload = {
        "schema": "cap.baseline-metrics/v1",
        "baseline_definition_id": "ML-M2-REMAINING-WORK-V1",
        "baseline_definition_version": "1.0.0",
        "partition": plan.partition,
        "m2_split_evaluated": "TEST",
        "dataset_version": dataset.dataset_version,
        "split_manifest_id": dataset.split_manifest.split_id,
        "oracle_data_included": False,
        "final_partition_accessed": False,
        "b0": {
            "sample_count": b0_eval.sample_count,
            "mae": round(b0_eval.mae, 6),
            "rmse": round(b0_eval.rmse, 6),
            "interval_coverage": round(b0_eval.interval_coverage, 6),
        },
        "b1": {
            "sample_count": b1_eval.sample_count,
            "mae": round(b1_eval.mae, 6),
            "rmse": round(b1_eval.rmse, 6),
            "interval_coverage": round(b1_eval.interval_coverage, 6),
        },
    }
    name, size, digest = _write_metrics_artifact(run_dir, payload)
    return {
        "dry_run": False,
        "baseline_definition_id": "ML-M2-REMAINING-WORK-V1",
        "baseline_definition_version": "1.0.0",
        "baseline_category": "BASELINE",
        "comparator_class": "Nominal & Historical Route-Family Mean Baseline",
        "seeds_executed": [],
        "metric_results": {
            "sample_count": b1_eval.sample_count,
            "b0_mae": round(b0_eval.mae, 6),
            "b1_mae": round(b1_eval.mae, 6),
            "b1_rmse": round(b1_eval.rmse, 6),
            "b1_interval_coverage": round(b1_eval.interval_coverage, 6),
        },
        "tokens_used": 0,
        "api_spend_usd": 0.0,
        "evidence_refs": [{"path": name, "sha256": digest, "bytes": size}],
        "metrics_sha256": digest,
        "artifact_files": [name],
    }


def run_rag_retrieval_baselines(
    plan: ExecutionPlan,
    _definition: Any,
    run_dir: Path,
) -> Mapping[str, Any]:
    """Execute reproducible RAG-B0..B3 ablation baselines strictly on DEV/CAL."""
    from datetime import UTC, datetime, timedelta

    from ai_intelligence.rag.access import (
        PolicyBoundRetriever,
        RetrievalEligibilityPolicy,
    )
    from ai_intelligence.rag.evaluation import (
        AblationArm,
        AblationArmId,
        ArmAvailability,
        RetrievalAblationPlan,
        RetrievalBinding,
        RetrievalQuery,
        RetrievalQuerySet,
        run_retrieval_ablation,
    )
    from ai_intelligence.rag.retrieval import (
        QdrantRetriever,
        RetrievalEntry,
        RetrievalMode,
        RetrievalProfile,
        SparseVocabulary,
    )
    from cap_rag_corpus_registry.records import (
        CorpusVersionRecord,
        KnowledgeChunkRecord,
    )
    from qdrant_client import QdrantClient

    if plan.partition not in {"DEVELOPMENT", "CALIBRATION"}:
        raise GovernanceError(f"RAG baseline forbids partition {plan.partition}")

    class _DeterministicFixtureEncoder:
        model_id = "fixture/deterministic-rag-baseline"
        model_version = "1.0.0"
        dimensions = 8

        def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
            vectors: list[list[float]] = []
            for text in texts:
                digest = hashlib.sha256(text.encode("utf-8")).digest()
                raw = [
                    ((digest[i] / 255.0) * 2.0) - 1.0 for i in range(self.dimensions)
                ]
                norm = sum(v * v for v in raw) ** 0.5 or 1.0
                vectors.append([v / norm for v in raw])
            return vectors

    now = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)
    doc_id = "dv_rag_baseline_fixture_v1"
    corpus_digest = hashlib.sha256(
        json.dumps([doc_id], separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    corpus = CorpusVersionRecord(
        corpus_version_id=f"cv_{corpus_digest}",
        document_version_ids=(doc_id,),
        content_sha256=corpus_digest,
        created_at=now,
    )
    texts = (
        "Spindle bearing thermal drift on CNC-04 causes dimensional excursion.",
        "Titanium Ti-6Al-4V chatter suppression during end milling.",
        "Coolant nozzle blockage triggers built-up edge on carbide insert.",
        "Tool wear threshold exceeded on work order WO-9001.",
    )
    chunks = []
    for ordinal, text in enumerate(texts):
        c_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        cid_raw = json.dumps(
            [doc_id, ("sec", f"p{ordinal + 1}"), c_sha, 0],
            separators=(",", ":"),
        ).encode("utf-8")
        chunks.append(
            KnowledgeChunkRecord(
                chunk_id=f"kc_{hashlib.sha256(cid_raw).hexdigest()}",
                document_version_id=doc_id,
                section_path=("sec", f"p{ordinal + 1}"),
                ordinal=ordinal,
                identity_occurrence=0,
                content=text,
                content_sha256=c_sha,
                source_location=f"fixture://rag-baseline/p{ordinal + 1}",
                chunk_policy_version="fixture/1",
            )
        )
    chunks_tuple = tuple(chunks)
    vocab = SparseVocabulary.from_chunks(corpus.corpus_version_id, chunks_tuple)
    encoder = _DeterministicFixtureEncoder()
    collection = RetrievalProfile.collection_for(
        corpus.corpus_version_id,
        vocab.vocabulary_id,
        encoder.model_id,
        encoder.model_version,
        encoder.dimensions,
    )
    entries = tuple(
        RetrievalEntry(
            c,
            {
                "rights_status": "APPROVED",
                "document_lifecycle": "ACTIVE",
                "effective_from_epoch_ms": int(
                    (now - timedelta(days=1)).timestamp() * 1000
                ),
                "effective_to_epoch_ms": None,
            },
        )
        for c in chunks_tuple
    )
    if plan.partition == "DEVELOPMENT":
        queries = (
            RetrievalQuery(
                "q-dev-1", "spindle bearing thermal drift", (chunks_tuple[0].chunk_id,)
            ),
            RetrievalQuery(
                "q-dev-2", "titanium chatter milling", (chunks_tuple[1].chunk_id,)
            ),
        )
    else:
        queries = (
            RetrievalQuery(
                "q-cal-1", "coolant nozzle built-up edge", (chunks_tuple[2].chunk_id,)
            ),
            RetrievalQuery("q-cal-2", "WO-9001 tool wear", (chunks_tuple[3].chunk_id,)),
        )
    query_set = RetrievalQuerySet(
        corpus_version_id=corpus.corpus_version_id, queries=queries
    )

    client = QdrantClient(":memory:")
    try:
        retriever = QdrantRetriever(client)
        bindings: dict[AblationArmId, RetrievalBinding] = {}
        for arm_id, mode in (
            (AblationArmId.SPARSE, RetrievalMode.SPARSE),
            (AblationArmId.DENSE, RetrievalMode.DENSE),
            (AblationArmId.HYBRID, RetrievalMode.HYBRID),
        ):
            profile = RetrievalProfile(
                corpus_version_id=corpus.corpus_version_id,
                collection_name=collection,
                mode=mode,
                sparse_vocabulary_id=vocab.vocabulary_id,
                dense_model_id=encoder.model_id,
                dense_model_version=encoder.model_version,
                dense_dimensions=encoder.dimensions,
                top_k=2,
                candidate_k=4,
            )
            if arm_id is AblationArmId.SPARSE:
                retriever.index_corpus(
                    profile=profile,
                    corpus=corpus,
                    entries=entries,
                    vocabulary=vocab,
                    encoder=encoder,
                )
            bindings[arm_id] = RetrievalBinding(
                profile=profile,
                vocabulary=vocab,
                encoder=None if mode is RetrievalMode.SPARSE else encoder,
            )
        ablation_plan = RetrievalAblationPlan(
            corpus_version_id=corpus.corpus_version_id,
            top_k=2,
            arms=(
                AblationArm(
                    AblationArmId.NO_RETRIEVAL, None, ArmAvailability.AVAILABLE
                ),
                AblationArm(
                    AblationArmId.SPARSE,
                    RetrievalMode.SPARSE,
                    ArmAvailability.AVAILABLE,
                ),
                AblationArm(
                    AblationArmId.DENSE, RetrievalMode.DENSE, ArmAvailability.AVAILABLE
                ),
                AblationArm(
                    AblationArmId.HYBRID,
                    RetrievalMode.HYBRID,
                    ArmAvailability.AVAILABLE,
                ),
                AblationArm(
                    AblationArmId.PROPOSED,
                    RetrievalMode.HYBRID,
                    ArmAvailability.WAITING_DECISION,
                    waiting_for=("reviewed-corpus-query-set",),
                ),
            ),
        )
        source_rev = getattr(plan, "source_revision", None)
        if not isinstance(source_rev, str) or len(source_rev) != 40:
            source_rev = "0" * 40
        report = run_retrieval_ablation(
            plan=ablation_plan,
            query_set=query_set,
            bindings=bindings,
            retriever=PolicyBoundRetriever(retriever),
            eligibility=RetrievalEligibilityPolicy(now),
            source_revision=source_rev,
        )
    finally:
        client.close()

    arms_summary = {
        arm_id: {
            "recall_at_k": arm["recall_at_k"],
            "mrr_at_k": arm["mrr_at_k"],
            "ndcg_at_k": arm["ndcg_at_k"],
            "query_count": arm["query_count"],
        }
        for arm_id, arm in report["arms"].items()
        if isinstance(arm, Mapping) and arm.get("status") == "EXECUTED"
    }
    payload = {
        "schema": "cap.baseline-metrics/v1",
        "baseline_definition_id": "RAG-ABLATION-B0-B3-V1",
        "baseline_definition_version": "1.0.0",
        "partition": plan.partition,
        "corpus_version_id": corpus.corpus_version_id,
        "query_set_id": query_set.query_set_id,
        "oracle_data_included": False,
        "final_partition_accessed": False,
        "arms": arms_summary,
    }
    name, size, digest = _write_metrics_artifact(run_dir, payload)
    hybrid = arms_summary["RAG-B3"]
    return {
        "dry_run": False,
        "baseline_definition_id": "RAG-ABLATION-B0-B3-V1",
        "baseline_definition_version": "1.0.0",
        "baseline_category": "BASELINE",
        "comparator_class": "RAG Sparse/Dense/Hybrid Ablation Baseline",
        "seeds_executed": [],
        "metric_results": {
            "query_count": len(queries),
            "hybrid_recall_at_k": round(float(hybrid["recall_at_k"]), 6),
            "hybrid_mrr_at_k": round(float(hybrid["mrr_at_k"]), 6),
            "hybrid_ndcg_at_k": round(float(hybrid["ndcg_at_k"]), 6),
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
