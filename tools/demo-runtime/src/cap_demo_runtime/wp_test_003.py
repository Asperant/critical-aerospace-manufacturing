"""Evaluator-side acceptance checks for WP-TEST-003 architecture scenarios.

This module consumes reports emitted by real scenario drivers. It does not create
service facts, infer missing outcomes, or promote component slices to full
architecture acceptance.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCENARIO_CHECKS: dict[str, tuple[str, ...]] = {
    "AV-SCEN-01": (
        "simulator_world",
        "artifact_ref",
        "vision_observation",
        "core_twin_genealogy_evidence",
        "ai_rca",
        "action_proposal",
        "scheduler_plan",
        "schedule_validation",
        "hitl_approval",
        "temporal_workflow",
        "core_command",
        "simulator_execution",
        "domain_events",
        "twin_projection",
        "effect_verification",
        "command_center_audit_trace",
        "world_isolation",
        "no_oracle_runtime_access",
    ),
    "AV-SCEN-02": (
        "equipment_failure",
        "core_twin_update",
        "scheduler_replanning",
        "schedule_validation",
        "hitl_approval",
        "governed_automation",
        "canonical_state_change",
        "effect_verification",
        "no_ai_dependency",
        "world_isolation",
    ),
    "AV-SCEN-03": (
        "normal_production",
        "acceptable_vision_evidence",
        "no_forced_rca",
        "no_protected_recovery",
        "world_isolation",
        "no_oracle_runtime_access",
    ),
    "AV-SCEN-04": (
        "fresh_approval_accepted",
        "stale_approval_rejected",
        "expired_approval_rejected",
        "replayed_approval_rejected",
        "mismatched_approval_rejected",
        "rejected_attempt_no_effect",
        "audit_recorded",
        "world_isolation",
    ),
}

_SHA256 = re.compile(r"^[0-9a-f]{40}$")
_METADATA_FIELDS = (
    "run_id",
    "source_revision",
    "source_main_sha",
    "environment_ref",
    "world_id",
    "branch_id",
    "correlation_id",
)


@dataclass(frozen=True)
class ScenarioEvaluation:
    scenario_id: str
    status: str
    report_ref: str | None
    run_id: str | None
    missing_checks: tuple[str, ...] = ()
    failed_checks: tuple[str, ...] = ()
    missing_metadata: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def evaluate_scenario_report(
    scenario_id: str,
    report: Any | None,
    *,
    expected_main_sha: str,
    report_ref: str | None = None,
) -> ScenarioEvaluation:
    """Fail closed unless a full, real, revision-bound scenario report is complete."""

    if scenario_id not in SCENARIO_CHECKS:
        raise ValueError(f"unsupported canonical scenario: {scenario_id}")
    required_checks = SCENARIO_CHECKS[scenario_id]
    if not _SHA256.fullmatch(expected_main_sha):
        raise ValueError("expected_main_sha must be a lowercase 40-character Git SHA")
    if report is None:
        return ScenarioEvaluation(
            scenario_id=scenario_id,
            status="NOT_YET_EXECUTED",
            report_ref=None,
            run_id=None,
            missing_checks=required_checks,
            reasons=("no scenario execution report was supplied",),
        )
    if not isinstance(report, dict):
        return ScenarioEvaluation(
            scenario_id=scenario_id,
            status="FAIL",
            report_ref=report_ref,
            run_id=None,
            reasons=("scenario report is not a JSON object",),
        )
    if report.get("scenario_id") != scenario_id:
        return ScenarioEvaluation(
            scenario_id=scenario_id,
            status="FAIL",
            report_ref=report_ref,
            run_id=report.get("run_id") if _text(report.get("run_id")) else None,
            reasons=("scenario report ID does not match its requested scenario",),
        )

    missing_metadata = [key for key in _METADATA_FIELDS if not _text(report.get(key))]
    reasons: list[str] = []
    source_main_sha = report.get("source_main_sha")
    if not isinstance(source_main_sha, str) or not _SHA256.fullmatch(source_main_sha):
        if "source_main_sha" not in missing_metadata:
            missing_metadata.append("source_main_sha")
        reasons.append("source main binding is absent or malformed")
    elif source_main_sha != expected_main_sha:
        reasons.append("report is bound to a different main revision")
    source_revision = report.get("source_revision")
    if not isinstance(source_revision, str) or not _SHA256.fullmatch(source_revision):
        if "source_revision" not in missing_metadata:
            missing_metadata.append("source_revision")
        reasons.append("scenario source revision is absent or malformed")

    if report.get("runtime_mode") != "REAL":
        reasons.append("runtime mode is not REAL")
    mocked_boundaries = report.get("mocked_boundaries")
    if not isinstance(mocked_boundaries, list) or mocked_boundaries:
        reasons.append("scenario report contains mocked or unknown boundaries")
    if report.get("full_scope") is not True:
        reasons.append("report does not claim the full canonical scenario scope")
    if report.get("oracle_labels_exposed_to_runtime") is not False:
        reasons.append("Oracle isolation was not explicitly verified")
    report_failed = report.get("status") == "FAIL"
    if report_failed:
        reasons.append("source scenario driver reported FAIL")

    checks = report.get("checks")
    by_name: dict[str, list[dict[str, Any]]] = {}
    if isinstance(checks, list):
        for check in checks:
            if isinstance(check, dict) and _text(check.get("name")):
                by_name.setdefault(check["name"], []).append(check)
    else:
        reasons.append("scenario report has no check list")

    missing_checks: list[str] = []
    failed_checks = sorted(
        name
        for name, matches in by_name.items()
        if any(check.get("passed") is False for check in matches)
    )
    for check_name in required_checks:
        matches = by_name.get(check_name, [])
        if not matches:
            missing_checks.append(check_name)
            continue
        if len(matches) != 1:
            if check_name not in failed_checks:
                failed_checks.append(check_name)
            reasons.append(f"check {check_name} is ambiguous")
            continue
        check = matches[0]
        if check.get("passed") is False:
            continue
        evidence_refs = check.get("evidence_refs")
        if (
            check.get("passed") is not True
            or not isinstance(evidence_refs, list)
            or not any(_text(reference) for reference in evidence_refs)
        ):
            missing_checks.append(check_name)

    if failed_checks or report_failed:
        status = "FAIL"
    elif missing_checks or missing_metadata or reasons:
        status = "PARTIAL"
    else:
        status = "PASS"
    return ScenarioEvaluation(
        scenario_id=scenario_id,
        status=status,
        report_ref=report_ref,
        run_id=report.get("run_id") if _text(report.get("run_id")) else None,
        missing_checks=tuple(missing_checks),
        failed_checks=tuple(failed_checks),
        missing_metadata=tuple(sorted(set(missing_metadata))),
        reasons=tuple(reasons),
    )


def _read_report(path: Path) -> dict[str, Any]:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read scenario report {path}: {exc}") from exc
    if not isinstance(report, dict):
        raise ValueError(f"scenario report must be an object: {path}")
    return report


def _evaluator_revision() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    revision = result.stdout.strip()
    return revision if _SHA256.fullmatch(revision) else None


def _report_argument(value: str) -> tuple[str, Path]:
    scenario_id, separator, raw_path = value.partition("=")
    if not separator or scenario_id not in SCENARIO_CHECKS or not raw_path:
        raise argparse.ArgumentTypeError(
            "report must be AV-SCEN-01=<path> for a canonical scenario"
        )
    return scenario_id, Path(raw_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-main-sha", required=True)
    parser.add_argument(
        "--report",
        action="append",
        type=_report_argument,
        default=[],
        help="scenario report as AV-SCEN-01=<path>; repeat for each available run",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if not _SHA256.fullmatch(args.source_main_sha):
        parser.error("--source-main-sha must be a lowercase 40-character Git SHA")

    reports: dict[str, tuple[dict[str, Any], Path]] = {}
    for scenario_id, path in args.report:
        if scenario_id in reports:
            parser.error(f"duplicate report supplied for {scenario_id}")
        try:
            reports[scenario_id] = (_read_report(path), path)
        except ValueError as exc:
            parser.error(str(exc))

    evaluations = []
    for scenario_id in SCENARIO_CHECKS:
        report, path = reports.get(scenario_id, (None, None))
        evaluation = evaluate_scenario_report(
            scenario_id,
            report,
            expected_main_sha=args.source_main_sha,
            report_ref=None if path is None else path.as_posix(),
        )
        evaluations.append(asdict(evaluation))

    statuses = [item["status"] for item in evaluations]
    overall = (
        "PASS"
        if all(status == "PASS" for status in statuses)
        else "FAIL"
        if "FAIL" in statuses
        else "INCOMPLETE"
    )
    payload = {
        "schema": "cap.wp-test-003.scenario-evaluation/v1",
        "scenario_set_ref": "docs/01_Master_Project_Specification.md#canonical-architecture-scenario-set",
        "source_main_sha": args.source_main_sha,
        "evaluator_revision": _evaluator_revision(),
        "generated_at": datetime.now(UTC).isoformat(),
        "overall_status": overall,
        "acceptance_claim": "NONE" if overall != "PASS" else "FOUR_SCENARIOS_PASS",
        "scenarios": evaluations,
    }
    output = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    if args.output is None:
        sys.stdout.write(output)
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8")
        print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
