"""Versioned DEV/CAL baseline runners & scoring contracts for RCA-B1 and VIS-F2 (CHG-154 / WP-RES-006).

Executes deterministic rules ONLY on caller-supplied DEVELOPMENT or CALIBRATION
synthetic evaluation cases, validates outputs against frozen JSON schemas, refuses
FINAL_TEST, and never fabricates labels, scores, or metrics.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema
import numpy as np
from numpy.typing import NDArray
from vision_service.baseline import MODEL_VERSION as VIS_F2_VERSION
from vision_service.baseline import ThresholdPolicy, detect

from .governance import GovernanceError, content_sha256

SCHEMAS_DIR = Path(__file__).resolve().parent / "schemas"
ALLOWED_PARTITIONS = frozenset({"DEVELOPMENT", "CALIBRATION"})
RCA_SCORING_PROTOCOL_VERSION = "rca-b1-exposure-recency-v1"


def _load_schema(name: str) -> dict[str, Any]:
    return json.loads((SCHEMAS_DIR / name).read_text("utf-8"))


def _validate_partition(partition: str) -> str:
    if partition not in ALLOWED_PARTITIONS:
        raise GovernanceError(
            f"partition {partition!r} rejected: only DEVELOPMENT and CALIBRATION are authorized"
        )
    return partition


def _ndcg_at_3(ranked_causes: Sequence[str], truth: set[str]) -> float:
    dcg = 0.0
    for idx, cause in enumerate(ranked_causes[:3], start=1):
        if cause in truth:
            dcg += 1.0 / math.log2(idx + 1)
    ideal_hits = min(3, len(truth))
    idcg = sum(1.0 / math.log2(idx + 1) for idx in range(1, ideal_hits + 1))
    return round(dcg / idcg, 6) if idcg > 0 else 0.0


def evaluate_rca_b1_exposure(
    case_set: Mapping[str, Any],
    *,
    baseline_version: str = "1.0.0",
) -> dict[str, Any]:
    """Score deterministic RCA-B1 exposure/recency ranking over a DEV/CAL case set."""
    _validate_partition(str(case_set.get("partition", "")))
    jsonschema.validate(
        instance=dict(case_set), schema=_load_schema("rca-case-set.v1.schema.json")
    )

    scored_cases: list[dict[str, Any]] = []
    top1_hits = 0
    top3_hits = 0
    insufficient_count = 0
    mrr_sum = 0.0
    ndcg_sum = 0.0

    for case in case_set["cases"]:
        prov = str(case["label_provenance"]).lower()
        if "prediction:" in prov or "model_output" in prov:
            raise GovernanceError(
                f"RCA case {case['case_id']!r} ground truth cannot derive from evaluated predictions"
            )
        truth = {str(c) for c in case["ground_truth_causes"]}
        exposures = list(case["genealogy_exposures"])
        ranked = sorted(
            exposures,
            key=lambda item: (
                -int(item["exposure_count"]),
                int(item["recency_rank"]),
                int(item["operation_step_distance"]),
                str(item["candidate_cause"]),
            ),
        )
        hypotheses = [
            {
                "candidate_cause": str(item["candidate_cause"]),
                "score": round(
                    float(item["exposure_count"])
                    / (
                        1.0
                        + float(item["recency_rank"])
                        + 0.1 * float(item["operation_step_distance"])
                    ),
                    6,
                ),
            }
            for item in ranked
        ]
        insufficient = len(hypotheses) == 0
        if insufficient:
            insufficient_count += 1
        ranked_causes = [h["candidate_cause"] for h in hypotheses]
        top1 = bool(ranked_causes and ranked_causes[0] in truth)
        top3 = any(c in truth for c in ranked_causes[:3])
        rr = 0.0
        for rank_idx, cause in enumerate(ranked_causes, start=1):
            if cause in truth:
                rr = round(1.0 / rank_idx, 6)
                break
        ndcg = _ndcg_at_3(ranked_causes, truth)
        top1_hits += int(top1)
        top3_hits += int(top3)
        mrr_sum += rr
        ndcg_sum += ndcg
        scored_cases.append(
            {
                "case_id": str(case["case_id"]),
                "ranked_hypotheses": hypotheses,
                "insufficient_evidence": insufficient,
                "reciprocal_rank": rr,
                "ndcg_at_3": ndcg,
                "top1_hit": top1,
                "top3_hit": top3,
            }
        )

    total = len(scored_cases)
    report: dict[str, Any] = {
        "schema": "cap.rca-baseline-score/v1",
        "baseline_id": "RCA-B1",
        "baseline_version": baseline_version,
        "comparator_class": "BC-2 Operational Baseline",
        "scoring_protocol_version": RCA_SCORING_PROTOCOL_VERSION,
        "partition": str(case_set["partition"]),
        "is_synthetic": True,
        "case_count": total,
        "top1_accuracy": round(top1_hits / total, 6),
        "top3_recall": round(top3_hits / total, 6),
        "mrr": round(mrr_sum / total, 6),
        "ndcg_at_3": round(ndcg_sum / total, 6),
        "insufficient_evidence_rate": round(insufficient_count / total, 6),
        "cases": scored_cases,
    }
    jsonschema.validate(
        instance=report, schema=_load_schema("rca-baseline-score.v1.schema.json")
    )
    return report


@dataclass(frozen=True, slots=True)
class VisionEvalCase:
    """Caller-supplied DEV/CAL synthetic inspection image with non-Oracle evaluation label."""

    sample_id: str
    world_id: str
    simulation_run_id: str
    branch_id: str
    image: NDArray[np.float64]
    expected_defect_present: bool
    label_source: str
    is_synthetic: bool = True

    def __post_init__(self) -> None:
        if not self.is_synthetic:
            raise GovernanceError(
                "Vision baseline eval supports explicit synthetic cases only"
            )
        lowered = self.label_source.strip().lower()
        if not lowered or "prediction:" in lowered or "oracle" in lowered:
            raise GovernanceError(
                f"invalid Vision eval label_source {self.label_source!r}: cannot use Oracle or model predictions"
            )


def evaluate_vision_f2_baseline(
    cases: Sequence[VisionEvalCase],
    *,
    partition: str,
    policy: ThresholdPolicy | None = None,
) -> dict[str, Any]:
    """Run deterministic VIS-F2 local-contrast baseline over caller-supplied DEV/CAL images."""
    _validate_partition(partition)
    if not cases:
        raise GovernanceError("at least one VisionEvalCase is required")

    tp = fp = tn = fn = 0
    sample_rows: list[dict[str, Any]] = []
    active_policy = policy or ThresholdPolicy()
    for case in cases:
        detection = detect(case.image, active_policy)
        predicted = bool(detection.candidates)
        expected = bool(case.expected_defect_present)
        if predicted and expected:
            tp += 1
        elif predicted and not expected:
            fp += 1
        elif not predicted and not expected:
            tn += 1
        else:
            fn += 1
        sample_rows.append(
            {
                "sample_id": case.sample_id,
                "world_id": case.world_id,
                "simulation_run_id": case.simulation_run_id,
                "branch_id": case.branch_id,
                "predicted_defect_present": predicted,
                "expected_defect_present": expected,
                "image_score": round(float(detection.image_score), 6),
                "candidate_count": len(detection.candidates),
                "label_source": case.label_source,
            }
        )

    precision = round(tp / (tp + fp), 6) if (tp + fp) > 0 else 0.0
    recall = round(tp / (tp + fn), 6) if (tp + fn) > 0 else 0.0
    f1 = (
        round((2.0 * precision * recall) / (precision + recall), 6)
        if (precision + recall) > 0
        else 0.0
    )
    fpr = round(fp / (fp + tn), 6) if (fp + tn) > 0 else 0.0

    report: dict[str, Any] = {
        "schema": "cap.vision-baseline-eval/v1",
        "baseline_id": "VIS-F2",
        "baseline_version": VIS_F2_VERSION,
        "comparator_class": "BC-2 Operational Baseline",
        "threshold_policy_version": active_policy.version,
        "partition": partition,
        "is_synthetic": True,
        "sample_count": len(sample_rows),
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "false_positive_rate": fpr,
        "samples": sample_rows,
    }
    jsonschema.validate(
        instance=report, schema=_load_schema("vision-baseline-eval.v1.schema.json")
    )
    return report


def write_scored_baseline_report(report: Mapping[str, Any], output_path: Path) -> str:
    """Write a schema-validated DEV/CAL baseline score deterministically (no overwrite)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    digest = content_sha256(dict(report), "nonexistent_sha256_field")
    encoded = json.dumps(
        dict(report), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    with output_path.open("xb") as stream:
        stream.write(encoded + b"\n")
    return digest
