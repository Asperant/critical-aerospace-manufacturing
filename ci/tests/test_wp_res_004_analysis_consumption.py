"""Cross-component consumption tests: RunManifest/BaselineRun -> AnalysisPackageV1."""

from __future__ import annotations

import json
import shutil
import sys
from decimal import Decimal
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _path in (REPO_ROOT / "tools", REPO_ROOT / "packages/analysis-package/src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from research_governance.analysis_consumer import (  # noqa: E402
    AnalysisConsumptionError,
    analyze_baseline_runs_v1,
    load_and_verify_baseline_run,
)

RUNS_ROOT = REPO_ROOT / "evidence/WP-RES-001/dev-cal-baselines-2026-12-22/runs"


def test_dev_cal_baseline_runs_consume_deterministically_through_analysis_package() -> (
    None
):
    run_dirs = sorted(RUNS_ROOT.iterdir())
    assert len(run_dirs) == 6
    verified = [load_and_verify_baseline_run(path) for path in run_dirs]

    first = analyze_baseline_runs_v1(
        "dep124-dev-cal",
        verified,
        paired_comparisons={
            "m1.brier_h10": (
                [Decimal("0.0752"), Decimal("0.0384")],
                [Decimal("0.070744"), Decimal("0.032727")],
            )
        },
    )
    second = analyze_baseline_runs_v1(
        "dep124-dev-cal",
        list(reversed(verified)),
        paired_comparisons={
            "m1.brier_h10": (
                [Decimal("0.0752"), Decimal("0.0384")],
                [Decimal("0.070744"), Decimal("0.032727")],
            )
        },
    )
    assert first["output_digest"] == second["output_digest"]
    assert first["frozen_input_digest"] == second["frozen_input_digest"]
    assert first["partitions"] == ["CALIBRATION", "DEVELOPMENT"]
    assert first["run_count"] == 6
    assert len(first["paired_comparisons"]) == 1


def test_tampered_metrics_file_and_sealed_final_partition_fail_closed(
    tmp_path: Path,
) -> None:
    src = RUNS_ROOT / "run-dep124-m1_history-dev-001"
    tampered = tmp_path / "tampered"
    shutil.copytree(src, tampered)
    (tampered / "baseline-metrics.json").write_text('{"tampered": true}\n')
    with pytest.raises(AnalysisConsumptionError, match="SHA-256 mismatch"):
        load_and_verify_baseline_run(tampered)

    final_dir = tmp_path / "final"
    shutil.copytree(src, final_dir)
    for fname in ("run-manifest.json", "baseline-run.json"):
        payload = json.loads((final_dir / fname).read_text(encoding="utf-8"))
        payload["partition"] = "FINAL_TEST"
        (final_dir / fname).write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(
        AnalysisConsumptionError, match="FINAL_TEST partition is sealed"
    ):
        load_and_verify_baseline_run(final_dir)
