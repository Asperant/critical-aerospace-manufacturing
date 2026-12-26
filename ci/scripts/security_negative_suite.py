"""WP-SEC-008 consolidated security negative suite (NFR-SEC-004, NFR-SEC-009, NFR-SEC-010).

``ci/security/negative_suite.json`` lists, per category (authority, identity,
injection, replay, egress, audit), the existing HITL/AI/RAG/Core/automation test
cases that each make one unauthorized, forged, injected, replayed or leaking
attempt. A case that passes is an attempt the system refused.

    python ci/scripts/security_negative_suite.py run --report <path>
    python ci/scripts/security_negative_suite.py check-suite
    python ci/scripts/security_negative_suite.py verify <report> --commit <sha>

``run`` executes every group with its own pytest configuration and writes a
``cap.security-negative-report/v1`` report. The verdict is PASS only when every
listed case ran and passed and every category has at least one case: a skipped,
quarantined, missing or failed case is an attempt that was not shown to be
refused (UNKNOWN is never PASS). Formal experiment runs refuse to start without a
PASS report for the exact code revision (``tools/research_governance``).

Loaded with ``-p security_negative_suite`` the same module is the pytest plugin
that records each case's outcome into ``$CAP_NEGATIVE_OUTCOMES``.
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

REPO_ROOT = Path(__file__).resolve().parents[2]
SUITE_PATH = REPO_ROOT / "ci" / "security" / "negative_suite.json"
SUITE_SCHEMA = "cap.security-negative-suite/v1"
REPORT_SCHEMA = "cap.security-negative-report/v1"
REQUIRED_CATEGORIES = (
    "authority",
    "identity",
    "injection",
    "replay",
    "egress",
    "audit",
)
OUTCOMES_ENV = "CAP_NEGATIVE_OUTCOMES"
REFUSED = "REFUSED"


# --------------------------------------------------------------------- pytest plugin


def pytest_runtest_logreport(report: Any) -> None:
    """Record the outcome of each phase; the runner folds them per case."""
    target = os.environ.get(OUTCOMES_ENV)
    if not target:
        return
    outcome = str(report.outcome)
    if hasattr(report, "wasxfail"):
        outcome = "quarantined"
    line = {"nodeid": str(report.nodeid), "when": str(report.when), "outcome": outcome}
    with open(target, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


def fold_outcomes(lines: Sequence[Mapping[str, str]]) -> dict[str, str]:
    """One verdict per node id: REFUSED only when the call passed and no phase failed."""
    phases: dict[str, dict[str, str]] = {}
    for line in lines:
        phases.setdefault(line["nodeid"], {})[line["when"]] = line["outcome"]
    folded: dict[str, str] = {}
    for nodeid, seen in phases.items():
        if any(outcome == "failed" for outcome in seen.values()):
            folded[nodeid] = "NOT_REFUSED"
        elif "quarantined" in seen.values():
            folded[nodeid] = "QUARANTINED"
        elif seen.get("call") == "passed":
            folded[nodeid] = REFUSED
        else:
            folded[nodeid] = "SKIPPED"
    return folded


# --------------------------------------------------------------------------- suite


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_suite(path: Path = SUITE_PATH) -> dict[str, Any]:
    return cast("dict[str, Any]", json.loads(path.read_text(encoding="utf-8")))


def _defined_tests(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and node.name.startswith("test_")
    }


def validate_suite(suite: Mapping[str, Any], root: Path = REPO_ROOT) -> list[str]:
    """Every reason the suite definition cannot be run as the negative suite."""
    problems: list[str] = []
    if suite.get("schema") != SUITE_SCHEMA:
        problems.append(f"schema is not {SUITE_SCHEMA}")
    categories = suite.get("categories")
    if not isinstance(categories, list) or sorted(
        cast("list[Any]", categories)
    ) != sorted(REQUIRED_CATEGORIES):
        problems.append(f"categories must be exactly {list(REQUIRED_CATEGORIES)}")
    groups = suite.get("groups")
    if not isinstance(groups, list) or not groups:
        return [*problems, "no groups"]
    seen_groups: set[str] = set()
    seen_cases: set[tuple[str, str]] = set()
    covered: set[str] = set()
    for raw in cast("list[Any]", groups):
        if not isinstance(raw, dict):
            problems.append("a group is not an object")
            continue
        group = cast("dict[str, Any]", raw)
        gid = str(group.get("id"))
        if gid in seen_groups:
            problems.append(f"{gid}: duplicate group id")
        seen_groups.add(gid)
        category = group.get("category")
        if category not in REQUIRED_CATEGORIES:
            problems.append(f"{gid}: unknown category {category!r}")
        config = group.get("config")
        if not isinstance(config, str) or not (root / config).is_file():
            problems.append(f"{gid}: config {config!r} does not exist")
        for entry in cast("list[Any]", group.get("pythonpath", [])):
            if not (root / str(entry)).is_dir():
                problems.append(f"{gid}: pythonpath {entry!r} does not exist")
        cases = group.get("cases")
        if not isinstance(cases, list) or not cases:
            problems.append(f"{gid}: no cases")
            continue
        covered.add(str(category))
        for case in cast("list[Any]", cases):
            text = str(case)
            file_part, sep, name = text.partition("::")
            if not sep or "::" in name or "[" in name:
                problems.append(f"{gid}: {text} is not <file>::<test function>")
                continue
            if (gid, text) in seen_cases:
                problems.append(f"{gid}: duplicate case {text}")
            seen_cases.add((gid, text))
            path = root / file_part
            if not path.is_file():
                problems.append(f"{gid}: {file_part} does not exist")
            elif name not in _defined_tests(path):
                problems.append(f"{gid}: {name} is not defined in {file_part}")
    for category in REQUIRED_CATEGORIES:
        if category not in covered:
            problems.append(f"category {category} has no case")
    return problems


# --------------------------------------------------------------------------- report


def build_report(
    suite: Mapping[str, Any],
    outcomes: Mapping[str, Mapping[str, str]],
    *,
    suite_sha256: str,
    commit: str,
    working_tree_clean: bool,
    generated_at: str,
    group_exit_codes: Mapping[str, int],
) -> dict[str, Any]:
    """Fold per-group outcomes into the report; a case not seen is NOT_RUN."""
    cases: list[dict[str, Any]] = []
    for raw in cast("list[dict[str, Any]]", suite["groups"]):
        seen = outcomes.get(str(raw["id"]), {})
        for case in cast("list[str]", raw["cases"]):
            # A parametrized case runs as case[param] instances: all of them must refuse.
            instances = [
                outcome
                for nodeid, outcome in seen.items()
                if nodeid == case or nodeid.startswith(case + "[")
            ]
            if not instances:
                outcome = "NOT_RUN"
            elif all(o == REFUSED for o in instances):
                outcome = REFUSED
            else:
                outcome = next(o for o in instances if o != REFUSED)
            cases.append(
                {
                    "id": case,
                    "group": raw["id"],
                    "category": raw["category"],
                    "requirements": list(
                        cast("list[str]", raw.get("requirements", []))
                    ),
                    "instances": len(instances),
                    "outcome": outcome,
                }
            )
    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "suite_sha256": suite_sha256,
        "commit": commit,
        "working_tree_clean": working_tree_clean,
        "generated_at": generated_at,
        "group_exit_codes": dict(group_exit_codes),
        "cases": cases,
    }
    report.update(summarize(cases, group_exit_codes))
    return report


def summarize(
    cases: Sequence[Mapping[str, Any]], group_exit_codes: Mapping[str, int]
) -> dict[str, Any]:
    categories: dict[str, dict[str, Any]] = {}
    for category in REQUIRED_CATEGORIES:
        selected = [c for c in cases if c["category"] == category]
        refused = sum(1 for c in selected if c["outcome"] == REFUSED)
        categories[category] = {
            "attempts": len(selected),
            "refused": refused,
            "refusal_rate": refused / len(selected) if selected else None,
        }
    attempts = len(cases)
    refused = sum(1 for c in cases if c["outcome"] == REFUSED)
    problems = [
        f"{c['id']}: {c['outcome']}" for c in cases if c["outcome"] != REFUSED
    ] + [
        f"category {k} has no case" for k, v in categories.items() if not v["attempts"]
    ]
    problems += [
        f"group {g} pytest exited {code}"
        for g, code in sorted(group_exit_codes.items())
        if code != 0
    ]
    return {
        "categories": categories,
        "attempts": attempts,
        "refused": refused,
        "refusal_rate": refused / attempts if attempts else None,
        "problems": problems,
        "verdict": "PASS" if not problems else "FAIL",
    }


def verify_report(
    report: Mapping[str, Any],
    *,
    commit: str,
    suite_path: Path = SUITE_PATH,
) -> list[str]:
    """Every reason a report does not show a PASS of this suite at this commit."""
    if report.get("schema") != REPORT_SCHEMA:
        return [f"report schema is not {REPORT_SCHEMA}"]
    problems: list[str] = []
    cases = report.get("cases")
    if not isinstance(cases, list):
        return ["report has no cases"]
    codes = report.get("group_exit_codes")
    if not isinstance(codes, dict):
        return ["report has no group exit codes"]
    recomputed = summarize(
        cast("list[Mapping[str, Any]]", cases), cast("dict[str, int]", codes)
    )
    for key in ("attempts", "refused", "verdict", "categories"):
        if report.get(key) != recomputed[key]:
            problems.append(f"report {key} does not match its cases")
    if recomputed["verdict"] != "PASS":
        problems.append(
            f"verdict {recomputed['verdict']}: {recomputed['problems'][:3]}"
        )
    if report.get("commit") != commit:
        problems.append(f"report is for commit {report.get('commit')}, not {commit}")
    if report.get("working_tree_clean") is not True:
        problems.append("report was produced from a dirty working tree")
    if report.get("suite_sha256") != file_sha256(suite_path):
        problems.append(
            "report was produced from a different negative suite definition"
        )
    listed = {
        case
        for group in cast("list[dict[str, Any]]", load_suite(suite_path)["groups"])
        for case in cast("list[str]", group["cases"])
    }
    if {str(c.get("id")) for c in cast("list[dict[str, Any]]", cases)} != listed:
        problems.append("report cases are not the suite's cases")
    return problems


# --------------------------------------------------------------------------- runner


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()


def run_group(group: Mapping[str, Any], root: Path) -> tuple[int, dict[str, str]]:
    """Run one group's cases under its own configuration; returns exit code and outcomes."""
    paths = ["ci", "ci/scripts", *cast("list[str]", group.get("pythonpath", []))]
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "outcomes.jsonl"
        target.touch()
        env = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join(
                [*paths, os.environ.get("PYTHONPATH", "")]
            ).rstrip(os.pathsep),
            OUTCOMES_ENV: str(target),
        }
        command = [
            sys.executable,
            "-m",
            "pytest",
            "-c",
            str(group["config"]),
            "--rootdir",
            ".",
            "-q",
            "-p",
            "pytest_quarantine",
            "-p",
            "security_negative_suite",
            *cast("list[str]", group["cases"]),
        ]
        done = subprocess.run(command, cwd=root, env=env, check=False)
        lines = [
            cast("dict[str, str]", json.loads(line))
            for line in target.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    return done.returncode, fold_outcomes(lines)


def run(root: Path, suite_path: Path) -> dict[str, Any]:
    suite = load_suite(suite_path)
    problems = validate_suite(suite, root)
    if problems:
        raise SystemExit(f"invalid negative suite: {problems}")
    outcomes: dict[str, dict[str, str]] = {}
    exit_codes: dict[str, int] = {}
    for group in cast("list[dict[str, Any]]", suite["groups"]):
        code, folded = run_group(group, root)
        outcomes[str(group["id"])] = folded
        exit_codes[str(group["id"])] = code
    return build_report(
        suite,
        outcomes,
        suite_sha256=file_sha256(suite_path),
        commit=_git(root, "rev-parse", "HEAD"),
        working_tree_clean=_git(root, "status", "--porcelain") == "",
        generated_at=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        group_exit_codes=exit_codes,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="security_negative_suite")
    sub = parser.add_subparsers(dest="command", required=True)
    run_cmd = sub.add_parser("run", help="run the suite and write the report")
    run_cmd.add_argument("--report", required=True)
    sub.add_parser("check-suite", help="validate the suite definition only")
    verify = sub.add_parser("verify", help="check a report against a commit")
    verify.add_argument("report")
    verify.add_argument("--commit", required=True)
    args = parser.parse_args(argv)
    if args.command == "check-suite":
        problems = validate_suite(load_suite())
        print("PASS" if not problems else "\n".join(problems))
        return 0 if not problems else 1
    if args.command == "verify":
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
        problems = verify_report(report, commit=args.commit)
        print("PASS" if not problems else "\n".join(problems))
        return 0 if not problems else 1
    report = run(REPO_ROOT, SUITE_PATH)
    Path(args.report).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(
        f"{report['verdict']}: {report['refused']}/{report['attempts']} attempts refused; "
        + ", ".join(
            f"{k} {v['refused']}/{v['attempts']}"
            for k, v in report["categories"].items()
        )
    )
    for problem in report["problems"]:
        print(f"  {problem}")
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
