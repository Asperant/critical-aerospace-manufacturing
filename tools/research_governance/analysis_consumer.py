"""Cross-component consumer binding RunManifest/BaselineRun artifacts into AnalysisPackageV1."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

_ANALYSIS_PKG_SRC = (
    Path(__file__).resolve().parents[2] / "packages/analysis-package/src"
)
if str(_ANALYSIS_PKG_SRC) not in sys.path:
    sys.path.insert(0, str(_ANALYSIS_PKG_SRC))

from cap_analysis_package import (  # noqa: E402  # type: ignore[import-not-found]
    AnalysisPackageV1,
    FrozenInputV1,
    PairedBootstrapV1,
    TableDataV1,
    holm_adjust_v1,
    paired_bootstrap_v1,
)

SCHEMA = "cap.research-analysis-consumption/v1"


class AnalysisConsumptionError(ValueError):
    """Raised when a research run artifact fails integrity or partition checks."""


@dataclass(frozen=True, slots=True)
class VerifiedBaselineRunArtifact:
    """Verified RunManifest + BaselineRun + artifact SHA-256 bindings."""

    run_dir: Path
    run_id: str
    baseline_run_id: str
    baseline_definition_id: str
    lane: str
    partition: str
    run_manifest_sha256: str
    baseline_run_sha256: str
    metrics: Mapping[str, Any]
    verified_file_digests: tuple[tuple[str, str], ...]


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical_digest(payload: object) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "ar_" + hashlib.sha256(encoded).hexdigest()


def load_and_verify_baseline_run(
    run_dir: Path, *, allow_final: bool = False
) -> VerifiedBaselineRunArtifact:
    """Load and cryptographically verify a RunManifest + BaselineRun directory."""
    resolved = run_dir.resolve()
    manifest_path = resolved / "run-manifest.json"
    baseline_path = resolved / "baseline-run.json"
    if not manifest_path.is_file() or not baseline_path.is_file():
        raise AnalysisConsumptionError(
            f"{run_dir}: run-manifest.json and baseline-run.json are required"
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AnalysisConsumptionError(f"{run_dir}: unreadable JSON: {exc}") from exc

    if manifest.get("schema") != "cap.run-manifest/v1":
        raise AnalysisConsumptionError(f"{run_dir}: invalid run-manifest schema")
    if baseline.get("schema") != "cap.baseline-run/v1":
        raise AnalysisConsumptionError(f"{run_dir}: invalid baseline-run schema")
    if manifest.get("status") != "SUCCEEDED":
        raise AnalysisConsumptionError(
            f"{run_dir}: run status must be SUCCEEDED, got {manifest.get('status')!r}"
        )

    partition = str(manifest.get("partition") or "")
    if partition == "FINAL_TEST" and not allow_final:
        raise AnalysisConsumptionError(
            f"{run_dir}: FINAL_TEST partition is sealed from DEV/CAL analysis"
        )
    if baseline.get("partition") != partition:
        raise AnalysisConsumptionError(
            f"{run_dir}: partition mismatch between run-manifest and baseline-run"
        )

    run_manifest_sha = str(manifest.get("manifest_sha256") or "")
    if baseline.get("run_manifest_sha256") != run_manifest_sha:
        raise AnalysisConsumptionError(
            f"{run_dir}: baseline-run.run_manifest_sha256 does not match run-manifest"
        )

    file_digests: dict[str, str] = {
        f"{resolved.name}/run-manifest.json": _file_sha256(manifest_path),
        f"{resolved.name}/baseline-run.json": _file_sha256(baseline_path),
    }
    for ref in baseline.get("evidence_refs", ()):
        if not isinstance(ref, Mapping):
            raise AnalysisConsumptionError(f"{run_dir}: malformed evidence_ref")
        rel_path = str(ref.get("path") or "")
        expected_sha = str(ref.get("sha256") or "")
        target = (resolved / rel_path).resolve()
        if resolved not in target.parents or not target.is_file():
            raise AnalysisConsumptionError(
                f"{run_dir}: missing referenced artifact {rel_path!r}"
            )
        actual_sha = _file_sha256(target)
        if actual_sha != expected_sha:
            raise AnalysisConsumptionError(
                f"{run_dir}: SHA-256 mismatch for {rel_path!r}"
            )
        file_digests[f"{resolved.name}/{rel_path}"] = actual_sha

    metrics = baseline.get("metric_results")
    if not isinstance(metrics, Mapping):
        raise AnalysisConsumptionError(f"{run_dir}: metric_results must be an object")

    return VerifiedBaselineRunArtifact(
        run_dir=resolved,
        run_id=str(manifest.get("run_id") or baseline.get("run_manifest_id") or ""),
        baseline_run_id=str(baseline.get("baseline_run_id") or ""),
        baseline_definition_id=str(baseline.get("baseline_definition_id") or ""),
        lane=str(manifest.get("lane") or ""),
        partition=partition,
        run_manifest_sha256=run_manifest_sha,
        baseline_run_sha256=str(baseline.get("baseline_run_sha256") or ""),
        metrics=dict(metrics),
        verified_file_digests=tuple(sorted(file_digests.items())),
    )


def build_frozen_input_from_runs(
    campaign_id: str,
    analysis_unit: str,
    runs: Sequence[VerifiedBaselineRunArtifact],
) -> FrozenInputV1:
    """Bind verified BaselineRun file digests into a FrozenInputV1."""
    refs: dict[str, str] = {}
    for run in runs:
        for path_key, sha in run.verified_file_digests:
            refs[path_key] = sha
    return FrozenInputV1(
        campaign_id=campaign_id,
        analysis_unit=analysis_unit,
        raw_output_refs=tuple(sorted(refs.items())),
    )


def analyze_baseline_runs_v1(
    campaign_id: str,
    runs: Sequence[VerifiedBaselineRunArtifact],
    *,
    analysis_unit: str = "RunManifest × Partition",
    package: Any | None = None,
    paired_comparisons: Mapping[str, tuple[Sequence[Decimal], Sequence[Decimal]]]
    | None = None,
    paired_p_values: Mapping[str, Decimal] | None = None,
) -> dict[str, Any]:
    """Consume verified BaselineRuns via AnalysisPackageV1 into a deterministic report."""
    if not runs:
        raise AnalysisConsumptionError("at least one verified baseline run is required")
    pkg = package or AnalysisPackageV1()
    frozen = build_frozen_input_from_runs(campaign_id, analysis_unit, runs)
    ordered_runs = sorted(runs, key=lambda r: (r.partition, r.lane, r.baseline_run_id))

    rows: list[tuple[str, str, str, str, str]] = []
    for run in ordered_runs:
        for metric_name, metric_val in sorted(run.metrics.items()):
            rows.append(
                (
                    run.baseline_run_id,
                    run.lane,
                    run.partition,
                    metric_name,
                    str(metric_val),
                )
            )
    table = TableDataV1(
        table_id=f"{campaign_id}-baseline-metrics",
        columns=("baseline_run_id", "lane", "partition", "metric", "value"),
        rows=tuple(rows),
    )

    bootstrap_results: list[dict[str, Any]] = []
    if paired_comparisons:
        for metric_key in sorted(paired_comparisons):
            base_vals, cand_vals = paired_comparisons[metric_key]
            unit_ids = tuple(f"unit-{i}" for i in range(len(base_vals)))
            summary: Any = paired_bootstrap_v1(
                PairedBootstrapV1(
                    unit_ids=unit_ids,
                    baseline=tuple(base_vals),
                    candidate=tuple(cand_vals),
                ),
                seed_material=f"{frozen.input_digest}:{metric_key}",
            )
            bootstrap_results.append(
                {
                    "metric_id": metric_key,
                    "unit_count": summary.unit_count,
                    "baseline_mean": str(summary.baseline_mean),
                    "candidate_mean": str(summary.candidate_mean),
                    "mean_delta_candidate_minus_baseline": str(
                        summary.mean_delta_candidate_minus_baseline
                    ),
                    "ci_low": str(summary.ci_low),
                    "ci_high": str(summary.ci_high),
                }
            )
    holm_adjusted = (
        {k: str(v) for k, v in sorted(holm_adjust_v1(dict(paired_p_values)).items())}
        if paired_p_values
        else {}
    )

    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "campaign_id": campaign_id,
        "package_id": pkg.package_id,
        "frozen_input_digest": frozen.input_digest,
        "run_count": len(ordered_runs),
        "partitions": sorted({r.partition for r in ordered_runs}),
        "table": {
            "table_id": table.table_id,
            "columns": list(table.columns),
            "rows": [list(row) for row in table.rows],
        },
        "paired_comparisons": bootstrap_results,
        "holm_adjusted_p_values": holm_adjusted,
    }
    payload["output_digest"] = _canonical_digest(payload)
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign-id", required=True)
    parser.add_argument("--run-dir", type=Path, action="append", required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    verified = [load_and_verify_baseline_run(path) for path in args.run_dir]
    report = analyze_baseline_runs_v1(args.campaign_id, verified)
    encoded = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(encoded, encoding="utf-8")
    else:
        print(encoded, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
