#!/usr/bin/env python3
"""CI isolation for untrusted contributions (WP-CICD-006, NFR-SEC-011, TEST-SEC-CIISOLATION).

NFR-SEC-011: untrusted fork/PR execution receives zero privileged Integration/
deployment credentials and never runs automatically on a sensitive runner
(02 CI/CD Security rule #108, SEC-INV-13, CI-INV-14).

The workflow permission model is derived from ``.github/workflows`` itself, so it
cannot drift from what GitHub actually runs:

* A job is *untrusted-reachable* for every untrusted trigger of its workflow
  (anything other than push, schedule, workflow_dispatch, merge_group) unless its
  ``if:`` provably excludes that event, or it only runs after a job that does.
  Jobs of a local reusable workflow inherit the reachability and token scope of
  the calling job.
* An untrusted-reachable job must get a read-only token (no ``write`` scope, no
  ``id-token: write``), no secret other than the job token, no ``secrets:
  inherit``, no deployment ``environment`` and only a GitHub-hosted runner.

Hardening rules hold for every workflow: no privileged-context trigger
(``pull_request_target``, ``workflow_run``), a declared read-only top-level
``permissions`` (wider scopes only per job), no ``${{ }}`` expression inside a
``run:`` script (values reach scripts through ``env:``), and every
``actions/checkout`` drops its credentials.

``--runtime`` adds what the running job actually received (runner environment,
OIDC token availability, whether the pull request comes from a fork) from the
GitHub Actions environment, so a PR run records a REAL observation as well.

Writes ``cap.ci-isolation-report/v1`` with ``--report``. Exit 0 on PASS, 1 on a
violation, 2 when the workflows or the runtime cannot be read (never a silent
pass).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO / ".github" / "workflows"

TRUSTED_TRIGGERS = frozenset({"push", "schedule", "workflow_dispatch", "merge_group"})
PRIVILEGED_TRIGGERS = frozenset({"pull_request_target", "workflow_run"})
PULL_REQUEST_FAMILY = frozenset(
    {"pull_request", "pull_request_review", "pull_request_review_comment"}
)
STATUS_FUNCTIONS = re.compile(r"\b(always|failure|cancelled|success)\s*\(")
HOSTED_RUNNER = re.compile(r"^(ubuntu|windows|macos)-[A-Za-z0-9.\-]+$")
SECRET_REF = re.compile(r"secrets\.([A-Za-z0-9_]+)|secrets\[")
EXPRESSION = re.compile(r"\$\{\{\s*(.*?)\s*\}\}", re.DOTALL)
# Expressions a run: script may still interpolate: values no contributor controls.
RUN_EXPRESSION_ALLOWLIST = frozenset({"job.status"})
EVENT_NE = re.compile(r"^github\.event_name\s*!=\s*'([a-z_]+)'$")
EVENT_EQ = re.compile(r"^github\.event_name\s*==\s*'([a-z_]+)'$")
REF_EQ_BRANCH = re.compile(r"^github\.ref\s*==\s*'refs/heads/[^']+'$")


class Unreadable(Exception):
    pass


def _as_dict(value: object) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def triggers(workflow: Mapping[Any, Any]) -> set[str]:
    # PyYAML reads the bare key `on` as the boolean True.
    raw = workflow.get("on", workflow.get(True))
    if isinstance(raw, str):
        return {raw}
    if isinstance(raw, list):
        return {str(t) for t in cast(list[object], raw)}
    if isinstance(raw, dict):
        return {str(t) for t in cast(dict[object, object], raw)}
    raise Unreadable("workflow has no readable `on:` triggers")


def _strip(expr: str) -> str:
    expr = expr.strip()
    match = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", expr, re.DOTALL)
    expr = match.group(1).strip() if match else expr
    while expr.startswith("(") and expr.endswith(")") and _balanced(expr[1:-1]):
        expr = expr[1:-1].strip()
    return expr


def _balanced(expr: str) -> bool:
    depth = 0
    for char in expr:
        depth += {"(": 1, ")": -1}.get(char, 0)
        if depth < 0:
            return False
    return depth == 0


def _top_level_split(expr: str, operator: str) -> list[str]:
    parts: list[str] = []
    depth, start, i = 0, 0, 0
    quoted = False
    while i < len(expr):
        char = expr[i]
        if char == "'":
            quoted = not quoted
        elif not quoted and char in "()":
            depth += 1 if char == "(" else -1
        elif not quoted and depth == 0 and expr.startswith(operator, i):
            parts.append(expr[start:i])
            start = i + len(operator)
            i = start
            continue
        i += 1
    parts.append(expr[start:])
    return [p.strip() for p in parts]


def excludes(condition: object, event: str) -> bool:
    """True only when the `if:` provably never holds for ``event``.

    Recognised conjuncts (joined by a top-level ``&&``): ``github.event_name !=
    'E'``, ``github.event_name == 'E'`` and ``github.ref == 'refs/heads/B'`` (a
    pull request runs on ``refs/pull/N/merge``). Anything else is treated as
    possibly true, so an unproven condition never hides a job.
    """
    if not isinstance(condition, str) or not condition.strip():
        return False
    expr = _strip(condition)
    if len(_top_level_split(expr, "||")) > 1:
        return all(excludes(part, event) for part in _top_level_split(expr, "||"))
    for conjunct in _top_level_split(expr, "&&"):
        conjunct = _strip(conjunct)
        if (m := EVENT_NE.match(conjunct)) and m.group(1) == event:
            return True
        if (m := EVENT_EQ.match(conjunct)) and m.group(1) != event:
            return True
        if REF_EQ_BRANCH.match(conjunct) and event in PULL_REQUEST_FAMILY:
            return True
    return False


def _needs(job: Mapping[str, Any]) -> list[str]:
    raw = job.get("needs")
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        return [str(n) for n in cast(list[object], raw)]
    return []


def reachable_events(
    jobs: Mapping[str, Any], events: Iterable[str]
) -> dict[str, set[str]]:
    """Untrusted events for which each job can run (fixed point over `needs`)."""
    events = set(events)
    result: dict[str, set[str]] = {}
    pending = dict(jobs)
    while pending:
        progressed = False
        for name, raw in list(pending.items()):
            job = _as_dict(raw)
            needs = _needs(job)
            if any(n in pending for n in needs):
                continue
            condition = job.get("if")
            runs_after_failures = isinstance(condition, str) and bool(
                STATUS_FUNCTIONS.search(condition)
            )
            reach = {e for e in events if not excludes(condition, e)}
            if needs and not runs_after_failures:
                for need in needs:
                    reach &= result.get(need, set(events))
            result[name] = reach
            del pending[name]
            progressed = True
        if not progressed:  # a needs cycle or a missing job: assume reachable
            for name in pending:
                result[name] = set(events)
            break
    return result


def privileged_scopes(permissions: object) -> list[str]:
    """Scopes beyond read-only. ``None`` (undeclared) is reported by the caller."""
    if permissions is None or permissions == "read-all" or permissions == {}:
        return []
    if permissions == "write-all":
        return ["write-all"]
    if isinstance(permissions, dict):
        return sorted(
            f"{scope}: {level}"
            for scope, level in cast(dict[str, object], permissions).items()
            if level == "write"
        )
    return [f"unrecognised permissions {permissions!r}"]


def runner_problem(runs_on: object) -> str | None:
    labels: list[object]
    if isinstance(runs_on, str):
        labels = [runs_on]
    elif isinstance(runs_on, list):
        labels = list(cast(list[object], runs_on))
    else:
        return f"runner {runs_on!r} is not a GitHub-hosted label"
    for label in labels:
        if not isinstance(label, str) or not HOSTED_RUNNER.match(label):
            return f"runner {label!r} is not a GitHub-hosted label"
    return None


def _steps(job: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = job.get("steps")
    items = cast(list[object], raw) if isinstance(raw, list) else []
    return [_as_dict(s) for s in items]


def hardening_violations(file: str, workflow: Mapping[Any, Any]) -> list[str]:
    found: list[str] = []
    for trigger in sorted(triggers(workflow) & PRIVILEGED_TRIGGERS):
        found.append(f"{file}: privileged-context trigger `{trigger}` is not allowed")
    top = workflow.get("permissions")
    if top is None and triggers(workflow) != {"workflow_call"}:
        # A reusable-only workflow declares nothing and so inherits its caller's scope.
        found.append(f"{file}: no top-level `permissions` (repository default applies)")
    elif _workflow_untrusted(workflow):
        for scope in privileged_scopes(top):
            found.append(
                f"{file}: top-level permission `{scope}` reaches untrusted events; "
                "widen per job instead"
            )
    for job_name, raw in _as_dict(workflow.get("jobs")).items():
        job = _as_dict(raw)
        for step in _steps(job):
            label = f"{file}: {job_name} step {step.get('name') or step.get('uses')!r}"
            for expr in EXPRESSION.findall(str(step.get("run", ""))):
                if expr.strip() not in RUN_EXPRESSION_ALLOWLIST:
                    found.append(
                        f"{label}: `${{{{ {expr.strip()} }}}}` interpolated into a run: "
                        "script (pass it through env:)"
                    )
            checkout = str(step.get("uses", "")).startswith("actions/checkout@")
            if (
                checkout
                and _as_dict(step.get("with")).get("persist-credentials") is not False
            ):
                found.append(f"{label}: checkout keeps the job token in .git/config")
    return found


def _workflow_untrusted(workflow: Mapping[Any, Any]) -> bool:
    return bool(triggers(workflow) - TRUSTED_TRIGGERS - {"workflow_call"})


def _local_reusable(uses: object) -> str | None:
    if isinstance(uses, str) and uses.startswith("./.github/workflows/"):
        return uses.removeprefix("./.github/workflows/")
    return None


def untrusted_job_records(
    workflows: Mapping[str, Mapping[Any, Any]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Untrusted-reachable jobs plus credential and runner violations."""
    records: list[dict[str, Any]] = []
    credential: list[str] = []
    runner: list[str] = []

    def visit(
        file: str,
        workflow: Mapping[Any, Any],
        events: set[str],
        inherited: object,
        via: str | None,
        depth: int,
    ) -> None:
        if depth > 4:
            raise Unreadable(
                f"{file}: reusable workflow nesting deeper than GitHub allows"
            )
        jobs = _as_dict(workflow.get("jobs"))
        reach = reachable_events(jobs, events)
        top = workflow.get("permissions", inherited)
        for name, raw in jobs.items():
            job = _as_dict(raw)
            job_events = sorted(reach.get(name, set()))
            if not job_events:
                continue
            label = f"{file}: {name}" + (f" (called by {via})" if via else "")
            permissions = job.get("permissions", top)
            called = _local_reusable(job.get("uses"))
            record: dict[str, Any] = {
                "workflow": file,
                "job": name,
                "called_by": via,
                "events": job_events,
                "permissions": permissions,
                "runs_on": job.get("runs-on"),
                "uses": job.get("uses"),
            }
            records.append(record)
            if permissions is None:
                credential.append(
                    f"{label}: token scope undeclared (repository default)"
                )
            for scope in privileged_scopes(permissions):
                credential.append(
                    f"{label}: untrusted events {job_events} get `{scope}`"
                )
            text = json.dumps(job, sort_keys=True, default=str)
            # `secrets[...]` matches with an empty name, so bracket access is never allowed.
            names = set(SECRET_REF.findall(text))
            if any(n != "GITHUB_TOKEN" for n in names) or "toJSON(secrets)" in text:
                credential.append(
                    f"{label}: a secret beyond the job token is referenced"
                )
            if job.get("secrets") is not None:
                credential.append(f"{label}: passes `secrets:` to a reusable workflow")
            if job.get("environment") is not None:
                credential.append(
                    f"{label}: deployment environment on untrusted events"
                )
            if called is not None:
                target = workflows.get(called)
                if target is None:
                    raise Unreadable(f"{label}: calls missing workflow {called}")
                visit(called, target, set(job_events), permissions, label, depth + 1)
            elif job.get("uses") is not None:
                continue  # an external reusable workflow: caller scope already checked
            elif (problem := runner_problem(job.get("runs-on"))) is not None:
                runner.append(f"{label}: {problem} on untrusted events {job_events}")

    for file, workflow in sorted(workflows.items()):
        untrusted = triggers(workflow) - TRUSTED_TRIGGERS - {"workflow_call"}
        if untrusted:
            visit(file, workflow, untrusted, None, None, 0)
    return records, credential, runner


def load_workflows(directory: Path) -> dict[str, dict[Any, Any]]:
    files = sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")])
    if not files:
        raise Unreadable(f"no workflows under {directory}")
    loaded: dict[str, dict[Any, Any]] = {}
    for path in files:
        try:
            data = yaml.safe_load(path.read_text("utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise Unreadable(f"{path.name}: {exc}") from exc
        if not isinstance(data, dict):
            raise Unreadable(f"{path.name}: not a workflow mapping")
        loaded[path.name] = cast(dict[Any, Any], data)
    return loaded


def runtime_observation(env: Mapping[str, str]) -> tuple[dict[str, Any], list[str]]:
    """What this job actually received, from the GitHub Actions environment."""
    if env.get("GITHUB_ACTIONS") != "true":
        raise Unreadable("--runtime needs a GitHub Actions job environment")
    event = env.get("GITHUB_EVENT_NAME", "")
    runner_environment = env.get("RUNNER_ENVIRONMENT")
    if not event or runner_environment is None:
        raise Unreadable("GITHUB_EVENT_NAME or RUNNER_ENVIRONMENT is missing")
    fork: bool | None = None
    event_path = env.get("GITHUB_EVENT_PATH")
    if event in PULL_REQUEST_FAMILY:
        if not event_path:
            raise Unreadable("pull request job without GITHUB_EVENT_PATH")
        try:
            payload = _as_dict(json.loads(Path(event_path).read_text("utf-8")))
        except (OSError, json.JSONDecodeError) as exc:
            raise Unreadable(f"event payload unreadable: {exc}") from exc
        head = _as_dict(_as_dict(payload.get("pull_request")).get("head"))
        fork_flag = _as_dict(head.get("repo")).get("fork")
        fork = fork_flag if isinstance(fork_flag, bool) else None
    observation: dict[str, Any] = {
        "event": event,
        "untrusted_event": event not in TRUSTED_TRIGGERS,
        "fork_pull_request": fork,
        "runner_environment": runner_environment,
        "oidc_token_available": bool(env.get("ACTIONS_ID_TOKEN_REQUEST_URL")),
    }
    problems: list[str] = []
    if observation["untrusted_event"]:
        if runner_environment != "github-hosted":
            problems.append(
                f"runtime: untrusted job ran on a {runner_environment!r} runner"
            )
        if observation["oidc_token_available"]:
            problems.append(
                "runtime: untrusted job can request an OIDC (id-token) credential"
            )
    return observation, problems


def build_report(
    workflows: Mapping[str, Mapping[Any, Any]],
    runtime: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    records, credential, runner = untrusted_job_records(workflows)
    hardening = [
        v
        for file, wf in sorted(workflows.items())
        for v in hardening_violations(file, wf)
    ]
    report: dict[str, Any] = {
        "schema": "cap.ci-isolation-report/v1",
        "requirement": "NFR-SEC-011",
        "verification": "TEST-SEC-CIISOLATION",
        "observed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "revision": os.environ.get("GITHUB_SHA"),
        "workflows": sorted(workflows),
        "untrusted_triggers": sorted(
            {t for wf in workflows.values() for t in triggers(wf)}
            - TRUSTED_TRIGGERS
            - {"workflow_call"}
        ),
        "untrusted_reachable_jobs": records,
        "measurement": {
            "metric": "privileged credentials / sensitive runners available to "
            "untrusted fork/PR jobs",
            "threshold": "= 0",
            "privileged_credentials": len(credential),
            "sensitive_runners": len(runner),
        },
        "violations": {
            "credential": credential,
            "runner": runner,
            "hardening": hardening,
        },
        "runtime": None,
        "result": "FAIL",
    }
    problems = [*credential, *runner, *hardening]
    if runtime is not None:
        observation, found = runtime_observation(runtime)
        report["runtime"] = observation
        report["violations"]["runtime"] = found
        problems += found
    if not problems:
        report["result"] = "PASS"
    return report, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="CI isolation for untrusted contributions (NFR-SEC-011)"
    )
    parser.add_argument("--workflows", type=Path, default=WORKFLOWS)
    parser.add_argument(
        "--runtime", action="store_true", help="add this job's observation"
    )
    parser.add_argument("--report", type=Path, help="write cap.ci-isolation-report/v1")
    args = parser.parse_args(argv)
    try:
        workflows = load_workflows(args.workflows)
        report, problems = build_report(
            workflows, dict(os.environ) if args.runtime else None
        )
    except Unreadable as exc:
        print(f"ci-isolation check UNREADABLE: {exc}", file=sys.stderr)
        return 2
    if args.report is not None:
        args.report.write_text(json.dumps(report, indent=2) + "\n", "utf-8")
    measurement = report["measurement"]
    print(
        f"ci-isolation: {len(workflows)} workflows, "
        f"{len(report['untrusted_reachable_jobs'])} untrusted-reachable jobs; "
        f"privileged credentials {measurement['privileged_credentials']}, "
        f"sensitive runners {measurement['sensitive_runners']}, "
        f"hardening {len(report['violations']['hardening'])}: {report['result']}"
    )
    if report["runtime"] is not None:
        print(f"ci-isolation runtime: {json.dumps(report['runtime'], sort_keys=True)}")
    for problem in problems:
        print(f"VIOLATION: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
