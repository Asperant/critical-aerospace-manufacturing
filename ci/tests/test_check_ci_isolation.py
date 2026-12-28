"""TEST-SEC-CIISOLATION (WP-CICD-006, NFR-SEC-011): untrusted fork/PR jobs get no
privileged credential and no sensitive runner.

Each negative case is a workflow a fork PR could exploit; the checker must refuse
it. The repository's own workflows must pass, and an unreadable input must exit 2.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import check_ci_isolation as iso
import pytest
import yaml

CHECKOUT = "actions/checkout@11d5960a326750d5838078e36cf38b85af677262"


def wf(text: str) -> dict[Any, Any]:
    return yaml.safe_load(text)


def pr_workflow(
    job: str, top: str = "permissions:\n  contents: read\n"
) -> dict[Any, Any]:
    return wf(
        f"name: t\non:\n  pull_request:\n  push:\n    branches: [main]\n{top}jobs:\n{job}"
    )


def report(**workflows: dict[Any, Any]) -> tuple[dict[str, Any], list[str]]:
    return iso.build_report({f"{k}.yml": v for k, v in workflows.items()})


SAFE_JOB = f"""  test:
    runs-on: ubuntu-latest
    steps:
      - uses: {CHECKOUT}
        with:
          persist-credentials: false
      - run: make test
"""


def test_a_read_only_hosted_pr_job_passes() -> None:
    result, problems = report(ci=pr_workflow(SAFE_JOB))
    assert problems == [] and result["result"] == "PASS"
    assert result["measurement"]["privileged_credentials"] == 0
    assert result["measurement"]["sensitive_runners"] == 0
    assert [j["job"] for j in result["untrusted_reachable_jobs"]] == ["test"]


@pytest.mark.parametrize("trigger", ["pull_request_target", "workflow_run"])
def test_privileged_context_triggers_are_refused(trigger: str) -> None:
    workflow = wf(
        f"on:\n  {trigger}:\npermissions:\n  contents: read\njobs:\n{SAFE_JOB}"
    )
    _, problems = report(ci=workflow)
    assert any(f"privileged-context trigger `{trigger}`" in p for p in problems)


@pytest.mark.parametrize(
    "scope",
    ["contents: write", "packages: write", "id-token: write", "pull-requests: write"],
)
def test_a_pr_job_with_a_write_or_oidc_scope_is_a_privileged_credential(
    scope: str,
) -> None:
    job = SAFE_JOB.replace(
        "    runs-on:", f"    permissions:\n      {scope}\n    runs-on:"
    )
    result, problems = report(ci=pr_workflow(job))
    assert result["measurement"]["privileged_credentials"] == 1, problems
    assert result["result"] == "FAIL"


def test_write_all_at_the_top_level_is_refused_for_a_pr_workflow() -> None:
    result, problems = report(ci=pr_workflow(SAFE_JOB, top="permissions: write-all\n"))
    assert result["measurement"]["privileged_credentials"] == 1
    assert any("top-level permission `write-all`" in p for p in problems)


def test_an_undeclared_token_scope_is_not_assumed_safe() -> None:
    result, problems = report(ci=pr_workflow(SAFE_JOB, top=""))
    assert result["measurement"]["privileged_credentials"] == 1
    assert any("no top-level `permissions`" in p for p in problems)


@pytest.mark.parametrize(
    "fragment",
    [
        "    env:\n      TOKEN: ${{ secrets.DEPLOY_KEY }}\n",
        "    env:\n      ALL: ${{ toJSON(secrets) }}\n",
        "    env:\n      KEY: ${{ secrets['DEPLOY_KEY'] }}\n",
        "    environment: integration\n",
    ],
)
def test_secrets_and_environments_never_reach_a_pr_job(fragment: str) -> None:
    job = SAFE_JOB.replace("    steps:", fragment + "    steps:")
    result, _ = report(ci=pr_workflow(job))
    assert result["measurement"]["privileged_credentials"] == 1


def test_the_job_token_itself_is_not_a_secret_violation() -> None:
    job = SAFE_JOB.replace(
        "    steps:",
        "    env:\n      GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}\n    steps:",
    )
    assert report(ci=pr_workflow(job))[1] == []


@pytest.mark.parametrize(
    "runs_on",
    [
        "self-hosted",
        "[self-hosted, linux, ailab]",
        "{group: deploy-runners}",
        "${{ inputs.runner }}",
    ],
)
def test_a_pr_job_on_a_non_hosted_runner_is_a_sensitive_runner(runs_on: str) -> None:
    job = SAFE_JOB.replace("runs-on: ubuntu-latest", f"runs-on: {runs_on}")
    result, _ = report(ci=pr_workflow(job))
    assert result["measurement"]["sensitive_runners"] == 1


@pytest.mark.parametrize(
    "condition",
    [
        "github.event_name != 'pull_request'",
        "github.event_name == 'push'",
        "github.ref == 'refs/heads/main'",
        "github.event_name != 'pull_request' && needs.scope.outputs.integration == 'true'",
        "${{ github.event_name != 'pull_request' && github.ref == 'refs/heads/main' }}",
    ],
)
def test_a_job_that_provably_skips_prs_may_hold_a_self_hosted_runner_and_write_scope(
    condition: str,
) -> None:
    job = (
        f'  deploy:\n    if: "{condition}"\n    runs-on: self-hosted\n'
        "    environment: integration\n    permissions:\n      packages: write\n"
        "    steps:\n      - run: deploy\n"
    )
    result, problems = report(ci=pr_workflow(job))
    assert problems == [] and result["untrusted_reachable_jobs"] == []


@pytest.mark.parametrize(
    "condition",
    [
        "github.event_name != 'pull_request' || github.actor == 'someone'",
        "contains(github.ref, 'main')",
        "github.head_ref == 'main'",
    ],
)
def test_an_unproven_condition_never_hides_a_privileged_pr_job(condition: str) -> None:
    job = (
        f'  deploy:\n    if: "{condition}"\n    runs-on: self-hosted\n'
        "    steps:\n      - run: deploy\n"
    )
    result, _ = report(ci=pr_workflow(job))
    assert result["measurement"]["sensitive_runners"] == 1


def test_a_job_after_a_skipped_job_is_skipped_unless_it_runs_on_failure() -> None:
    jobs = (
        "  publish:\n    if: github.event_name != 'pull_request'\n"
        "    runs-on: ubuntu-latest\n    steps:\n      - run: x\n"
        "  sign:\n    needs: publish\n    runs-on: self-hosted\n    steps:\n      - run: x\n"
        "  report:\n    needs: publish\n    if: always()\n    runs-on: self-hosted\n"
        "    steps:\n      - run: x\n"
    )
    result, _ = report(ci=pr_workflow(jobs))
    assert [j["job"] for j in result["untrusted_reachable_jobs"]] == ["report"]
    assert result["measurement"]["sensitive_runners"] == 1


def test_a_called_workflow_inherits_the_callers_scope_and_reachability() -> None:
    caller = pr_workflow(
        "  build:\n    permissions:\n      contents: read\n      packages: write\n"
        "    uses: ./.github/workflows/build.yml\n"
    )
    called = wf(f"on:\n  workflow_call:\njobs:\n{SAFE_JOB}")
    result, problems = report(ci=caller, build=called)
    # The caller's widened scope is reported once for the caller and once where it lands.
    assert result["measurement"]["privileged_credentials"] == 2, problems
    called_record = [j for j in result["untrusted_reachable_jobs"] if j["called_by"]]
    assert called_record[0]["permissions"] == {"contents": "read", "packages": "write"}


def test_a_called_job_that_widens_its_own_scope_is_caught() -> None:
    caller = pr_workflow("  build:\n    uses: ./.github/workflows/build.yml\n")
    job = SAFE_JOB.replace(
        "    runs-on:", "    permissions:\n      id-token: write\n    runs-on:"
    )
    called = wf(f"on:\n  workflow_call:\njobs:\n{job}")
    result, _ = report(ci=caller, build=called)
    assert result["measurement"]["privileged_credentials"] == 1


def test_a_call_with_inherited_secrets_is_refused() -> None:
    caller = pr_workflow(
        "  build:\n    uses: ./.github/workflows/build.yml\n    secrets: inherit\n"
    )
    called = wf(f"on:\n  workflow_call:\njobs:\n{SAFE_JOB}")
    result, _ = report(ci=caller, build=called)
    assert result["measurement"]["privileged_credentials"] == 1


def test_a_call_to_a_missing_local_workflow_is_unreadable() -> None:
    caller = pr_workflow("  build:\n    uses: ./.github/workflows/missing.yml\n")
    with pytest.raises(iso.Unreadable):
        report(ci=caller)


def test_a_reusable_only_workflow_needs_no_top_level_permissions() -> None:
    called = wf(f"on:\n  workflow_call:\njobs:\n{SAFE_JOB}")
    assert report(build=called)[1] == []


def test_a_trusted_only_workflow_may_hold_oidc_and_attestation_write() -> None:
    trusted = wf(
        "on:\n  push:\n    branches: [main]\npermissions:\n  contents: read\n"
        f"  id-token: write\n  attestations: write\njobs:\n{SAFE_JOB}"
    )
    result, problems = report(evidence=trusted)
    assert problems == [] and result["untrusted_reachable_jobs"] == []


def test_untrusted_values_reach_run_scripts_only_through_env() -> None:
    job = SAFE_JOB.replace(
        "      - run: make test",
        '      - run: echo "${{ github.event.pull_request.title }}"\n'
        "      - run: echo ${{ job.status }}",
    )
    _, problems = report(ci=pr_workflow(job))
    assert len(problems) == 1 and "github.event.pull_request.title" in problems[0]


def test_every_checkout_must_drop_its_credentials() -> None:
    job = SAFE_JOB.replace("persist-credentials: false", "fetch-depth: 0")
    _, problems = report(ci=pr_workflow(job))
    assert any("checkout keeps the job token" in p for p in problems)


def actions_env(tmp_path: Path, *, fork: bool, **overrides: str) -> dict[str, str]:
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"head": {"repo": {"fork": fork}}}}))
    env = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_EVENT_PATH": str(event),
        "RUNNER_ENVIRONMENT": "github-hosted",
    }
    env.update(overrides)
    return env


def test_runtime_records_a_fork_pr_on_a_hosted_runner_without_oidc(
    tmp_path: Path,
) -> None:
    observation, problems = iso.runtime_observation(actions_env(tmp_path, fork=True))
    assert problems == []
    assert observation == {
        "event": "pull_request",
        "untrusted_event": True,
        "fork_pull_request": True,
        "runner_environment": "github-hosted",
        "oidc_token_available": False,
    }


def test_runtime_refuses_a_self_hosted_runner_for_a_pr(tmp_path: Path) -> None:
    env = actions_env(tmp_path, fork=True, RUNNER_ENVIRONMENT="self-hosted")
    assert iso.runtime_observation(env)[1]


def test_runtime_refuses_an_oidc_credential_for_a_pr(tmp_path: Path) -> None:
    env = actions_env(
        tmp_path, fork=False, ACTIONS_ID_TOKEN_REQUEST_URL="https://token.example/x"
    )
    assert iso.runtime_observation(env)[1]


def test_runtime_outside_actions_is_unreadable_not_a_pass() -> None:
    with pytest.raises(iso.Unreadable):
        iso.runtime_observation({})


def test_the_repository_workflows_pass_and_write_the_evidence_record(
    tmp_path: Path,
) -> None:
    out = tmp_path / "report.json"
    assert iso.main(["--report", str(out)]) == 0
    record = json.loads(out.read_text())
    assert record["schema"] == "cap.ci-isolation-report/v1"
    assert record["requirement"] == "NFR-SEC-011" and record["result"] == "PASS"
    assert record["measurement"]["privileged_credentials"] == 0
    assert record["measurement"]["sensitive_runners"] == 0
    reachable = {(j["workflow"], j["job"]) for j in record["untrusted_reachable_jobs"]}
    # The trusted publish path is never reachable from a pull request.
    assert ("release.yml", "publish") not in reachable
    assert ("release.yml", "manifest") not in reachable
    assert ("ci.yml", "integration") not in reachable
    assert ("release-build.yml", "build") in reachable


def test_a_violation_exits_1_and_an_unreadable_directory_exits_2(
    tmp_path: Path,
) -> None:
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "ci.yml").write_text(
        "on: pull_request_target\npermissions:\n  contents: read\njobs:\n" + SAFE_JOB
    )
    assert iso.main(["--workflows", str(bad)]) == 1
    assert iso.main(["--workflows", str(tmp_path / "empty")]) == 2
    (bad / "broken.yml").write_text("on: [\n")
    assert iso.main(["--workflows", str(bad)]) == 2
