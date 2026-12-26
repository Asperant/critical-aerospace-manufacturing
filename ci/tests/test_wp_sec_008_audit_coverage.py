"""TEST-SEC-008-003: protected-action audit coverage verification (NFR-SEC-010).

Each case starts from the automation service's checked-in workflow history
contract fixtures and changes one fact, recomputing the content digest so the
record stays a valid contract instance unless the case is about tampering.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import protected_action_audit_coverage as coverage
import pytest

V1 = coverage.CONTRACTS / "automation-workflow-history.v1.json"
V2 = coverage.CONTRACTS / "automation-branch-workflow-history.v1.json"


def fixture(path: Path = V1) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def variant(base: dict[str, Any] | None = None, **changes: Any) -> dict[str, Any]:
    record = copy.deepcopy(base if base is not None else fixture())
    record.update(changes)
    record["content_digest"] = coverage.content_digest(record)
    return record


def v2() -> dict[str, Any]:
    # Both contract fixtures describe the same run; the branch one gets its own run id.
    return variant(fixture(V2), run_id="run-002")


def outcome(**changes: Any) -> dict[str, Any]:
    result = copy.deepcopy(fixture()["outcome"])
    result.update(changes)
    return result


def report(
    *records: dict[str, Any], automatic: frozenset[str] = frozenset()
) -> dict[str, Any]:
    return coverage.build_report(
        list(records),
        automatic_command_types=automatic,
        source="test",
        source_sha256="0" * 64,
        generated_at="2026-12-26T00:00:00+00:00",
    )


def dims(result: dict[str, Any], index: int = 0) -> dict[str, str]:
    return result["actions"][index]["dimensions"]


def test_the_contract_fixtures_are_fully_covered() -> None:
    result = report(fixture(V1), v2())
    assert result["verdict"] == "PASS" and result["gaps"] == []
    assert result["actions_audited"] == 2
    assert all(v["coverage"] == 1.0 for v in result["coverage"].values())


def test_a_missing_approval_is_a_gap_unless_the_command_type_is_declared_automatic() -> (
    None
):
    record = variant(approval_link=None)
    gap = report(record)
    assert dims(gap)["approval"] == "MISSING" and gap["verdict"] == "FAIL"
    declared = report(record, automatic=frozenset({record["command_type"]}))
    assert dims(declared)["approval"] == "NOT_APPLICABLE"
    assert declared["verdict"] == "PASS"
    assert declared["automatic_command_types"] == [record["command_type"]]


def test_an_approval_for_another_action_is_not_coverage() -> None:
    link = dict(fixture()["approval_link"], action_id="act-other")
    result = report(variant(approval_link=link))
    assert dims(result)["approval"] == "MISSING"


def test_a_tampered_record_fails_its_binding() -> None:
    record = fixture()
    record["plan_id"] = "plan-forged"
    result = report(record)
    assert dims(result)["binding"] == "MISSING"
    assert "content_digest does not recompute" in result["gaps"][0]


@pytest.mark.parametrize(
    "changes",
    [
        {
            "state": "ACCEPTED",
            "terminal": False,
            "effect_verified": False,
            "core_event_id": None,
            "twin_status": None,
        },
        {
            "state": "UNKNOWN_VERIFY_REQUIRED",
            "effect_verified": False,
            "reasons": ["ACK_NOT_CONFIRMED"],
            "core_outcome": None,
            "core_event_id": None,
            "twin_status": None,
        },
    ],
)
def test_an_unverified_effect_is_a_gap(changes: dict[str, Any]) -> None:
    result = report(variant(outcome=outcome(**changes)))
    assert dims(result)["effect"] == "MISSING" and result["verdict"] == "FAIL"
    assert dims(result)["command"] == "COVERED"


def test_a_core_rejection_needs_no_effect_verification() -> None:
    rejected = outcome(
        state="REJECTED",
        effect_verified=False,
        reasons=["CORE_REJECTED"],
        core_outcome="REJECTED",
        core_event_id=None,
        twin_status=None,
    )
    result = report(variant(outcome=rejected))
    assert dims(result)["effect"] == "NOT_APPLICABLE" and result["verdict"] == "PASS"


def test_a_completed_action_without_an_outcome_has_no_command_record() -> None:
    result = report(variant(outcome=None))
    assert dims(result)["command"] == "MISSING"
    assert dims(result)["effect"] == "MISSING"


def test_a_command_outcome_for_other_content_is_not_coverage() -> None:
    result = report(variant(outcome=outcome(command_digest="sha256:" + "d" * 64)))
    assert dims(result)["command"] == "MISSING"


def test_a_run_cancelled_before_any_decision_has_nothing_else_to_audit() -> None:
    record = variant(
        approval_link=None,
        outcome=None,
        workflow_state="CANCELLED",
        engine_status="CANCELED",
        end_reason="CANCEL_REQUESTED",
    )
    result = report(record)
    assert result["records_rejected"] == [], result["records_rejected"]
    assert dims(result) == {
        "binding": "COVERED",
        "actor": "COVERED",
        "approval": "NOT_APPLICABLE",
        "command": "NOT_APPLICABLE",
        "effect": "NOT_APPLICABLE",
    }


def test_in_flight_runs_are_listed_not_audited_and_nothing_audited_fails() -> None:
    record = variant(observation="LAST_OBSERVED")
    result = report(record)
    assert result["records_rejected"] == [], result["records_rejected"]
    assert result["in_flight_not_audited"] == [
        {"workflow_id": record["workflow_id"], "run_id": record["run_id"]}
    ]
    assert result["verdict"] == "FAIL"
    assert "no protected action was audited" in result["gaps"]


def test_duplicate_and_contract_invalid_records_are_rejected() -> None:
    broken = fixture()
    del broken["timeline"]
    result = report(fixture(), fixture(), broken)
    assert result["actions_audited"] == 1
    assert len(result["records_rejected"]) == 2
    assert result["verdict"] == "FAIL"


def test_the_cli_reads_a_history_page_and_refuses_unreadable_input(
    tmp_path: Path,
) -> None:
    page = tmp_path / "page.json"
    page.write_text(json.dumps({"items": [fixture(V1), v2()]}), encoding="utf-8")
    out = tmp_path / "report.json"
    assert coverage.main([str(page), "--report", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["actions_audited"] == 2
    gap = tmp_path / "gap.json"
    gap.write_text(json.dumps([variant(approval_link=None)]), encoding="utf-8")
    assert coverage.main([str(gap), "--report", str(out)]) == 1
    bad = tmp_path / "bad.json"
    bad.write_text("[1, 2]", encoding="utf-8")
    assert coverage.main([str(bad), "--report", str(out)]) == 2
