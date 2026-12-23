"""WP-RES-006 DEV/CAL frozen scoring contracts for RCA-B1 and VIS-F2 baselines."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from research_governance.baseline_runner import (  # noqa: E402
    evaluate_rca_b1_exposure,
    evaluate_vision_f2_baseline,
)
from research_governance.governance import GovernanceError  # noqa: E402
from research_governance.rca_vision_baselines import VisionEvalCase  # noqa: E402


def _rca_cases(*, partition: str = "DEVELOPMENT") -> dict[str, object]:
    return {
        "schema": "cap.rca-case-set/v1",
        "case_set_id": "rca-dev-cases-01",
        "dataset_version": "rca-syn-dev-v1",
        "split_manifest_id": "rca-split-v1",
        "partition": partition,
        "is_synthetic": True,
        "cases": [
            {
                "case_id": "case-1",
                "world_id": "DEMO-WORLD",
                "simulation_run_id": "run-1",
                "branch_id": "PRIMARY",
                "genealogy_exposures": [
                    {
                        "candidate_cause": "CNC-01:SPINDLE",
                        "exposure_count": 4,
                        "recency_rank": 0,
                        "operation_step_distance": 1,
                    },
                    {
                        "candidate_cause": "FIXTURE-02",
                        "exposure_count": 2,
                        "recency_rank": 2,
                        "operation_step_distance": 3,
                    },
                ],
                "ground_truth_causes": ["CNC-01:SPINDLE"],
                "label_provenance": "synthetic-simulator-fault-injection:v1",
            },
            {
                "case_id": "case-2",
                "world_id": "DEMO-WORLD",
                "simulation_run_id": "run-2",
                "branch_id": "PRIMARY",
                "genealogy_exposures": [
                    {
                        "candidate_cause": "COOLANT-PUMP",
                        "exposure_count": 5,
                        "recency_rank": 0,
                        "operation_step_distance": 0,
                    },
                    {
                        "candidate_cause": "TOOL-07",
                        "exposure_count": 3,
                        "recency_rank": 1,
                        "operation_step_distance": 1,
                    },
                ],
                "ground_truth_causes": ["TOOL-07"],
                "label_provenance": "synthetic-simulator-fault-injection:v1",
            },
            {
                "case_id": "case-3",
                "world_id": "DEMO-WORLD",
                "simulation_run_id": "run-3",
                "branch_id": "PRIMARY",
                "genealogy_exposures": [],
                "ground_truth_causes": ["UNKNOWN-SOURCE"],
                "label_provenance": "synthetic-simulator-fault-injection:v1",
            },
        ],
    }


def test_rca_b1_exposure_scoring_computes_exact_mrr_ndcg_and_rejects_final() -> None:
    report = evaluate_rca_b1_exposure(_rca_cases(partition="CALIBRATION"))
    assert report["schema"] == "cap.rca-baseline-score/v1"
    assert report["baseline_id"] == "RCA-B1"
    assert report["case_count"] == 3
    assert abs(float(report["top1_accuracy"]) - (1 / 3)) < 1e-5
    assert abs(float(report["top3_recall"]) - (2 / 3)) < 1e-5
    assert abs(float(report["mrr"]) - ((1.0 + 0.5 + 0.0) / 3)) < 1e-5
    assert abs(float(report["insufficient_evidence_rate"]) - (1 / 3)) < 1e-5

    with pytest.raises(GovernanceError, match="FINAL_TEST"):
        evaluate_rca_b1_exposure(_rca_cases(partition="FINAL_TEST"))


def test_vision_f2_baseline_eval_detects_synthetic_defect_and_rejects_oracle_or_final() -> (
    None
):
    clean = np.full((64, 64), 0.5, dtype=np.float64)
    defective = np.full((64, 64), 0.5, dtype=np.float64)
    defective[20:26, 20:26] = 0.05  # sharp dark local contrast streak/spot

    report = evaluate_vision_f2_baseline(
        [
            VisionEvalCase(
                sample_id="vis-syn-1",
                world_id="DEMO-WORLD",
                simulation_run_id="run-1",
                branch_id="PRIMARY",
                image=clean,
                expected_defect_present=False,
                label_source="synthetic-defect-generator:clean-v1",
            ),
            VisionEvalCase(
                sample_id="vis-syn-2",
                world_id="DEMO-WORLD",
                simulation_run_id="run-2",
                branch_id="PRIMARY",
                image=defective,
                expected_defect_present=True,
                label_source="synthetic-defect-generator:spot-v1",
            ),
        ],
        partition="DEVELOPMENT",
    )
    assert report["schema"] == "cap.vision-baseline-eval/v1"
    assert report["baseline_id"] == "VIS-F2"
    assert report["tp"] == 1
    assert report["tn"] == 1
    assert report["precision"] == 1.0
    assert report["recall"] == 1.0

    with pytest.raises(GovernanceError, match="Oracle"):
        VisionEvalCase(
            sample_id="bad",
            world_id="DEMO-WORLD",
            simulation_run_id="run-1",
            branch_id="PRIMARY",
            image=clean,
            expected_defect_present=False,
            label_source="oracle-leak",
        )
    with pytest.raises(GovernanceError, match="FINAL_TEST"):
        evaluate_vision_f2_baseline(
            [
                VisionEvalCase(
                    sample_id="vis-syn-1",
                    world_id="DEMO-WORLD",
                    simulation_run_id="run-1",
                    branch_id="PRIMARY",
                    image=clean,
                    expected_defect_present=False,
                    label_source="synthetic-defect-generator:clean-v1",
                )
            ],
            partition="FINAL_TEST",
        )
