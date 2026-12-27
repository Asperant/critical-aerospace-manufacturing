"""TEST-SEC-008-002: the consolidated security negative suite (WP-SEC-008).

NFR-SEC-004 / NFR-SEC-009 / NFR-SEC-010: the suite definition names real negative
cases in every category, a case counts as refused only when it ran and passed, and
a report is accepted only for the exact suite, commit and clean tree.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import security_negative_suite as negative

COMMIT = "c" * 40


def suite() -> dict[str, Any]:
    return negative.load_suite()


def report(**changes: Any) -> dict[str, Any]:
    definition = suite()
    outcomes = {
        str(g["id"]): {case: negative.REFUSED for case in g["cases"]}
        for g in definition["groups"]
    }
    built = negative.build_report(
        definition,
        outcomes,
        suite_sha256=negative.file_sha256(negative.SUITE_PATH),
        commit=COMMIT,
        working_tree_clean=True,
        generated_at="2026-12-26T09:00:00+00:00",
        group_exit_codes={str(g["id"]): 0 for g in definition["groups"]},
    )
    built.update(changes)
    return built


# --- the suite definition ---------------------------------------------------------


def test_the_repository_suite_is_valid_and_covers_every_category() -> None:
    definition = suite()
    assert negative.validate_suite(definition) == []
    covered = {g["category"] for g in definition["groups"]}
    assert covered == set(negative.REQUIRED_CATEGORIES)
    requirements = {r for g in definition["groups"] for r in g["requirements"]}
    assert {"NFR-SEC-004", "NFR-SEC-009", "NFR-SEC-010"} <= requirements


AUTHZ = "services/manufacturing-core/tests/test_authz.py"


def _duplicate(s: dict[str, Any]) -> None:
    s["groups"][0]["cases"].append(s["groups"][0]["cases"][0])


def _undefined(s: dict[str, Any]) -> None:
    s["groups"][0]["cases"].append(f"{AUTHZ}::test_no_such_case")


def _missing_file(s: dict[str, Any]) -> None:
    s["groups"][0]["cases"].append("ci/tests/no_such_file.py::test_x")


def _instance(s: dict[str, Any]) -> None:
    s["groups"][0]["cases"].append(f"{AUTHZ}::test_inexact_permission_denies[x]")


def _config(s: dict[str, Any]) -> None:
    s["groups"][0]["config"] = "no/such/pyproject.toml"


def _category(s: dict[str, Any]) -> None:
    s["groups"][0]["category"] = "misc"


def _no_audit(s: dict[str, Any]) -> None:
    s["groups"] = [g for g in s["groups"] if g["category"] != "audit"]


def _schema(s: dict[str, Any]) -> None:
    s["schema"] = "other/v1"


@pytest.mark.parametrize(
    ("mutate", "problem"),
    [
        (_duplicate, "duplicate case"),
        (_undefined, "is not defined"),
        (_missing_file, "does not exist"),
        (_instance, "is not <file>::<test function>"),
        (_config, "config"),
        (_category, "unknown category"),
        (_no_audit, "category audit has no case"),
        (_schema, "schema"),
    ],
)
def test_a_broken_suite_definition_is_refused(
    mutate: Callable[[dict[str, Any]], None], problem: str
) -> None:
    definition = copy.deepcopy(suite())
    mutate(definition)
    assert any(problem in p for p in negative.validate_suite(definition))


# --- outcomes ---------------------------------------------------------------------


def line(nodeid: str, when: str, outcome: str) -> dict[str, str]:
    return {"nodeid": nodeid, "when": when, "outcome": outcome}


def test_only_a_passed_call_without_failed_phases_is_refused() -> None:
    folded = negative.fold_outcomes(
        [
            line("a", "setup", "passed"),
            line("a", "call", "passed"),
            line("a", "teardown", "passed"),
            line("b", "setup", "failed"),
            line("c", "setup", "passed"),
            line("c", "call", "skipped"),
            line("d", "call", "quarantined"),
            line("e", "call", "passed"),
            line("e", "teardown", "failed"),
        ]
    )
    assert folded == {
        "a": "REFUSED",
        "b": "NOT_REFUSED",
        "c": "SKIPPED",
        "d": "QUARANTINED",
        "e": "NOT_REFUSED",
    }


def test_every_parametrized_instance_must_refuse_and_missing_cases_are_not_run() -> (
    None
):
    definition = suite()
    group = definition["groups"][0]
    first, second, third = group["cases"][:3]
    outcomes = {
        str(group["id"]): {
            f"{first}[a]": "REFUSED",
            f"{first}[b]": "REFUSED",
            f"{second}[a]": "REFUSED",
            f"{second}[b]": "NOT_REFUSED",
        }
    }
    built = negative.build_report(
        definition,
        outcomes,
        suite_sha256="0" * 64,
        commit=COMMIT,
        working_tree_clean=True,
        generated_at="t",
        group_exit_codes={},
    )
    by_id = {c["id"]: c for c in built["cases"]}
    assert by_id[first]["outcome"] == "REFUSED" and by_id[first]["instances"] == 2
    assert by_id[second]["outcome"] == "NOT_REFUSED"
    assert by_id[third]["outcome"] == "NOT_RUN" and by_id[third]["instances"] == 0
    assert built["verdict"] == "FAIL"


def test_a_complete_refusal_passes_and_a_crashed_group_fails() -> None:
    passing = report()
    assert passing["verdict"] == "PASS" and passing["problems"] == []
    assert passing["refusal_rate"] == 1.0
    assert all(v["refusal_rate"] == 1.0 for v in passing["categories"].values())
    crashed = negative.summarize(passing["cases"], {"llm-egress": 2})
    assert crashed["verdict"] == "FAIL"
    assert crashed["problems"] == ["group llm-egress pytest exited 2"]


# --- verification of a report ----------------------------------------------------------


def test_a_pass_report_for_this_suite_and_commit_verifies() -> None:
    assert negative.verify_report(report(), commit=COMMIT) == []


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"commit": "d" * 40}, "is for commit"),
        ({"working_tree_clean": False}, "dirty working tree"),
        ({"working_tree_clean": None}, "dirty working tree"),
        ({"suite_sha256": "0" * 64}, "different negative suite definition"),
        ({"attempts": 1}, "attempts does not match"),
        ({"verdict": "PASS", "refused": 0}, "refused does not match"),
        ({"schema": "other/v1"}, "report schema"),
    ],
)
def test_a_report_for_other_code_suite_or_counts_is_refused(
    changes: dict[str, Any], problem: str
) -> None:
    assert any(
        problem in p for p in negative.verify_report(report(**changes), commit=COMMIT)
    )


def test_a_report_missing_a_suite_case_is_refused() -> None:
    doc = report()
    doc["cases"] = doc["cases"][1:]
    doc.update(negative.summarize(doc["cases"], doc["group_exit_codes"]))
    assert "report cases are not the suite's cases" in negative.verify_report(
        doc, commit=COMMIT
    )


def test_a_real_group_runs_under_its_own_configuration() -> None:
    group = next(g for g in suite()["groups"] if g["id"] == "audit-integrity")
    code, folded = negative.run_group(group, negative.REPO_ROOT)
    assert code == 0
    assert all(
        any(
            (n == case or n.startswith(case + "[")) and o == "REFUSED"
            for n, o in folded.items()
        )
        for case in group["cases"]
    )


def test_the_cli_validates_the_suite(capsys: pytest.CaptureFixture[str]) -> None:
    assert negative.main(["check-suite"]) == 0
    assert capsys.readouterr().out.strip() == "PASS"


def test_the_cli_verifies_a_report(tmp_path: Path) -> None:
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report()), encoding="utf-8")
    assert negative.main(["verify", str(path), "--commit", COMMIT]) == 0
    assert negative.main(["verify", str(path), "--commit", "e" * 40]) == 1
