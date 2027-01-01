"""Preflight gaps, release identity checks and CLI exit codes (self-tests only)."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from cap_e2e.__main__ import main
from cap_e2e.common import HarnessError, Status
from cap_e2e.preflight import REAL_PROBES, load_bindings, overall, run_preflight
from cap_e2e.producers import PRODUCERS
from cap_e2e.scenario import PUBLIC, load_evaluator, load_scenario
from cap_release.manifest import build_manifest, contract_catalog_version
from cap_release.registry import ImageRegistry, load_registry
from e2e_doubles import ROOT

SCENARIO = load_scenario()


def bindings(**changes: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "schema": "cap.e2e-bindings/v1",
        "environment_id": "INTEGRATION",
        "release_manifest": None,
        "deployment_record": None,
        "environment_manifest": None,
        "stage_timeout_s": 30,
        "approval_timeout_s": 60,
        "producers": {},
        "oracle_denied_credential_refs": {
            "vision": None,
            "ai": None,
            "scheduler": None,
        },
    }
    value.update(changes)
    return value


def write(tmp_path: Path, name: str, value: Any) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(value))
    return path


def test_every_missing_producer_is_named_with_its_node_and_owner() -> None:
    findings, manifest = run_preflight(SCENARIO, bindings(), ROOT)
    assert manifest is None and overall(findings) is Status.UNAVAILABLE
    by_check = {f.check: f for f in findings}
    for producer in PRODUCERS:
        found = by_check[f"producer.{producer.capability}"]
        assert found.status is Status.UNAVAILABLE
        assert (found.node, found.owner) == (producer.node, producer.owner)
        assert found.work_packages and found.artifact
    assert by_check["release.manifest"].status is Status.UNAVAILABLE
    assert by_check["scenario.frozen"].status is Status.UNAVAILABLE
    # DEP-178..187 plus the DEP-177 milestone check: all E2E-01 entry edges.
    assert {p.edge for p in PRODUCERS if p.edge} == {
        f"DEP-{n}" for n in range(178, 188)
    }
    for check in ("milestone.m2_contract_readiness", "environment.manifest"):
        assert by_check[check].status is Status.UNAVAILABLE
    for participant in ("bff_api", "postgresql", "event_broker", "artifact_storage"):
        assert f"producer.{participant}" in by_check


def test_a_configured_binding_is_not_proof_without_a_real_probe() -> None:
    bound = {
        "ai_triage": {"endpoint": "http://ai", "identity": "ai", "credential_ref": None}
    }
    findings, _ = run_preflight(SCENARIO, bindings(producers=bound), ROOT)
    found = next(f for f in findings if f.check == "producer.ai_triage")
    assert found.status is Status.UNAVAILABLE and "no real probe" in found.detail
    # Only the published read boundaries owned by this WP have a probe (test_probes).
    assert "ai_triage" not in REAL_PROBES


@pytest.mark.parametrize(
    "bad",
    [
        {"extra": 1},
        {"stage_timeout_s": 0},
        {"producers": {"unknown": {}}},
        {
            "producers": {
                "ai_triage": {
                    "endpoint": "http://u:pw@h",
                    "identity": "i",
                    "credential_ref": None,
                }
            }
        },
        {
            "producers": {
                "ai_triage": {
                    "endpoint": "http://h",
                    "identity": "i",
                    "credential_ref": "not-a-name",
                }
            }
        },
        {
            "producers": {
                "ai_triage": {
                    "endpoint": "http://h",
                    "identity": "i",
                    "credential_ref": None,
                    "password": "x",
                }
            }
        },
    ],
)
def test_bindings_cannot_carry_secrets_or_unknown_parts(
    tmp_path: Path, bad: dict[str, Any]
) -> None:
    with pytest.raises(HarnessError):
        load_bindings(write(tmp_path, "b.json", bindings(**bad)))


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def release_repo(tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    """A throwaway repository with one contract and a manifest for its commit."""
    repo = tmp_path / "repo"
    registry_dir = repo / "packages/contracts/registry"
    registry_dir.mkdir(parents=True)
    (registry_dir / "x.v1.json").write_text("{}")
    (repo / "release").mkdir()
    (repo / "release/VERSION").write_text("0.1.0\n")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    images: ImageRegistry = load_registry(ROOT)
    manifest = build_manifest(
        repo,
        ImageRegistry(images.owner, images.images, ()),
        {image.name: "sha256:" + "a" * 64 for image in images.images},
        commit=git(repo, "rev-parse", "HEAD"),
        run_id=1,
        run_attempt=1,
        run_url="https://github.com/o/r/actions/runs/1",
        created_at=dt.datetime(2026, 12, 3, tzinfo=dt.UTC),
    )
    assert manifest["contract_catalog_version"] == contract_catalog_version(repo)
    return repo, manifest


def release_findings(
    tmp_path: Path, repo: Path, manifest: dict[str, Any]
) -> dict[str, Status]:
    path = write(tmp_path, "manifest.json", manifest)
    findings, _ = run_preflight(SCENARIO, bindings(release_manifest=str(path)), repo)
    return {f.check: f.status for f in findings}


def test_release_identity_is_checked_against_the_checkout(tmp_path: Path) -> None:
    repo, manifest = release_repo(tmp_path)
    clean = release_findings(tmp_path, repo, manifest)
    for check in ("manifest", "main_derived", "no_manual_patch", "contracts"):
        assert clean[f"release.{check}"] is Status.PASS, check
    assert clean["release.workflow_definition"] is Status.UNAVAILABLE
    assert clean["release.deployment"] is Status.UNAVAILABLE

    (repo / "patched.txt").write_text("manual patch")
    assert (
        release_findings(tmp_path, repo, manifest)["release.no_manual_patch"]
        is Status.FAIL
    )
    (repo / "packages/contracts/registry/x.v1.json").write_text('{"a":1}')
    assert (
        release_findings(tmp_path, repo, manifest)["release.contracts"] is Status.FAIL
    )
    branch = {**manifest, "source": {**manifest["source"], "ref": "refs/heads/wp/x"}}
    assert (
        release_findings(tmp_path, repo, branch)["release.main_derived"] is Status.FAIL
    )
    broken = {**manifest, "release_id": "REL-bad"}
    assert release_findings(tmp_path, repo, broken)["release.manifest"] is Status.FAIL


def test_the_scenario_is_valid_and_keeps_expectations_separate(tmp_path: Path) -> None:
    expected = load_evaluator(SCENARIO).document
    (option,) = expected["allowed_recovery_alternatives"]
    assert option["dispatch_equipment_id"] == "CNC-5AX-02"
    assert SCENARIO.document["lots"][0]["eligible_equipment_ids"] is None
    assert expected["anomaly_class"] is None
    assert "dispatch" not in json.dumps(SCENARIO.document)
    assert len(SCENARIO.digest) == 64 and SCENARIO.digest == load_scenario().digest
    for change in (
        {"lots": SCENARIO.document["lots"][:1] * 2},
        {"inspection": {"subject_lot_id": "LOT-Z", "generator_version": None}},
        {"environment_id": "DEMO"},
    ):
        path = write(tmp_path, "s.json", {**json.loads(PUBLIC.read_text()), **change})
        with pytest.raises(HarnessError):
            load_scenario(path)


def test_cli_reports_unavailable_and_refuses_bad_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write(tmp_path, "bindings.json", bindings())
    common = ["--bindings", str(config), "--checkout", str(ROOT)]
    assert main(["preflight", *common]) == 3
    assert json.loads(capsys.readouterr().out)["result"] == "UNAVAILABLE"
    out = tmp_path / "formal"
    command = ["run", *common, "--stage", "FORMAL_A", "--out", str(out)]
    assert main([*command, "--world-id", "w-1"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["driver"] is None and report["gaps"]
    assert main(["verify", "--run", str(out), "--checkout", str(ROOT)]) == 3
    assert json.loads(capsys.readouterr().out)["formal_accepted"] is False
    first = (out / "evaluation-001.json").read_bytes()
    saved = json.loads(first)
    assert saved["formal_accepted"] is False and saved["gates"]
    assert saved["disposition_store"] is None
    assert any("disposition store" in r for r in saved["formal_refusals"])
    assert saved["manual_interventions"] == [] and saved["checkout_commit"]
    assert main(["invalidate", "--run", str(out), "--reason", "manual patch"]) == 0
    capsys.readouterr()
    assert main(["verify", "--run", str(out), "--checkout", str(ROOT)]) == 1
    capsys.readouterr()
    again = json.loads((out / "evaluation-002.json").read_text())
    assert again["manual_interventions"] == ["manual patch"]
    assert (out / "evaluation-001.json").read_bytes() == first
    runs = ["--run-a", str(out), "--run-b", str(out), "--checkout", str(ROOT)]
    assert main(["compare", *runs]) == 1  # the same run is not RUN-A and RUN-B
    capsys.readouterr()
    assert main(command) == 2  # the run directory exists
    capsys.readouterr()
    assert main(["verify", "--run", str(tmp_path / "no"), "--checkout", "."]) == 2
