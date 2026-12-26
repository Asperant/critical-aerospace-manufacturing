"""Tests for WP-RES-006 M2 and RAG baseline executors."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from research_governance.baseline_runner import (  # noqa: E402
    run_m2_history_baselines,
    run_rag_retrieval_baselines,
)
from research_governance.experiment_runner import BUILTIN_EXECUTORS  # noqa: E402
from research_governance.governance import GovernanceError  # noqa: E402


def test_builtin_executors_include_m2_and_rag_baselines() -> None:
    assert "m2-history-baselines" in BUILTIN_EXECUTORS
    assert "rag-retrieval-baselines" in BUILTIN_EXECUTORS


@pytest.mark.parametrize("partition", ["DEVELOPMENT", "CALIBRATION"])
def test_m2_and_rag_baselines_run_on_dev_and_cal(
    tmp_path: Path, partition: str
) -> None:
    plan = SimpleNamespace(partition=partition)
    m2_dir = tmp_path / f"m2-{partition.lower()}"
    m2_dir.mkdir()
    m2_res = run_m2_history_baselines(plan, None, m2_dir)
    assert m2_res["baseline_definition_id"] == "ML-M2-REMAINING-WORK-V1"
    assert m2_res["metric_results"]["sample_count"] > 0

    rag_dir = tmp_path / f"rag-{partition.lower()}"
    rag_dir.mkdir()
    rag_res = run_rag_retrieval_baselines(plan, None, rag_dir)
    assert rag_res["baseline_definition_id"] == "RAG-ABLATION-B0-B3-V1"
    assert rag_res["metric_results"]["hybrid_recall_at_k"] > 0.0


def test_m2_and_rag_baselines_forbid_final_test(tmp_path: Path) -> None:
    plan = SimpleNamespace(partition="FINAL_TEST")
    with pytest.raises(GovernanceError, match="forbids partition FINAL_TEST"):
        run_m2_history_baselines(plan, None, tmp_path)
    with pytest.raises(GovernanceError, match="forbids partition FINAL_TEST"):
        run_rag_retrieval_baselines(plan, None, tmp_path)
