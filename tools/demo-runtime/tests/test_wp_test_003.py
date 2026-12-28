"""Evaluator mechanics only; these synthetic inputs are never scenario evidence."""

from __future__ import annotations

from cap_demo_runtime.wp_test_003 import SCENARIO_CHECKS, evaluate_scenario_report

MAIN_SHA = "a" * 40


def _report(scenario_id: str) -> dict[str, object]:
    return {
        "scenario_id": scenario_id,
        "run_id": "unit-test-only",
        "source_revision": "b" * 40,
        "source_main_sha": MAIN_SHA,
        "environment_ref": "unit-test-only",
        "world_id": "UNIT-TEST-WORLD",
        "branch_id": "UNIT-TEST-BRANCH",
        "correlation_id": "unit-test-only",
        "runtime_mode": "REAL",
        "mocked_boundaries": [],
        "full_scope": True,
        "oracle_labels_exposed_to_runtime": False,
        "checks": [
            {
                "name": name,
                "passed": True,
                "evidence_refs": [f"unit-test-only/{name}"],
            }
            for name in SCENARIO_CHECKS[scenario_id]
        ],
    }


def test_absent_scenario_report_is_not_yet_executed() -> None:
    result = evaluate_scenario_report("AV-SCEN-01", None, expected_main_sha=MAIN_SHA)

    assert result.status == "NOT_YET_EXECUTED"
    assert set(result.missing_checks) == set(SCENARIO_CHECKS["AV-SCEN-01"])


def test_complete_bound_report_can_pass_the_evaluator() -> None:
    result = evaluate_scenario_report(
        "AV-SCEN-04", _report("AV-SCEN-04"), expected_main_sha=MAIN_SHA
    )

    assert result.status == "PASS"
    assert result.missing_checks == ()
    assert result.failed_checks == ()


def test_fixture_report_cannot_pass_full_scenario_acceptance() -> None:
    report = _report("AV-SCEN-02")
    report["runtime_mode"] = "FIXTURE"

    result = evaluate_scenario_report("AV-SCEN-02", report, expected_main_sha=MAIN_SHA)

    assert result.status == "PARTIAL"
    assert "runtime mode is not REAL" in result.reasons


def test_component_slice_report_cannot_pass_full_scenario_acceptance() -> None:
    report = _report("AV-SCEN-01")
    report["full_scope"] = False
    report["scope_level"] = "COMPONENT_SLICE"

    result = evaluate_scenario_report("AV-SCEN-01", report, expected_main_sha=MAIN_SHA)

    assert result.status == "PARTIAL"
    assert "report does not claim the full canonical scenario scope" in result.reasons


def test_missing_check_evidence_stays_partial() -> None:
    report = _report("AV-SCEN-03")
    checks = report["checks"]
    assert isinstance(checks, list)
    checks[0] = {"name": checks[0]["name"], "passed": True, "evidence_refs": []}

    result = evaluate_scenario_report("AV-SCEN-03", report, expected_main_sha=MAIN_SHA)

    assert result.status == "PARTIAL"
    assert result.missing_checks == (checks[0]["name"],)


def test_observed_negative_outcome_fails_the_scenario() -> None:
    report = _report("AV-SCEN-04")
    checks = report["checks"]
    assert isinstance(checks, list)
    checks[1] = {
        "name": checks[1]["name"],
        "passed": False,
        "evidence_refs": ["unit-test-only/contradiction"],
    }

    result = evaluate_scenario_report("AV-SCEN-04", report, expected_main_sha=MAIN_SHA)

    assert result.status == "FAIL"
    assert result.failed_checks == (checks[1]["name"],)


def test_unexpected_negative_check_cannot_be_hidden() -> None:
    report = _report("AV-SCEN-03")
    checks = report["checks"]
    assert isinstance(checks, list)
    checks.append(
        {
            "name": "unexpected_failure",
            "passed": False,
            "evidence_refs": ["unit-test-only/contradiction"],
        }
    )

    result = evaluate_scenario_report("AV-SCEN-03", report, expected_main_sha=MAIN_SHA)

    assert result.status == "FAIL"
    assert result.failed_checks == ("unexpected_failure",)


def test_stale_main_binding_cannot_pass() -> None:
    report = _report("AV-SCEN-01")
    report["source_main_sha"] = "c" * 40

    result = evaluate_scenario_report("AV-SCEN-01", report, expected_main_sha=MAIN_SHA)

    assert result.status == "PARTIAL"
    assert "report is bound to a different main revision" in result.reasons
