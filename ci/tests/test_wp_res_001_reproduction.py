"""WP-RES-001 / REPRO-NONOWNER-001: RunManifest reproduction check."""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import research_governance.reproduction as reproduction  # noqa: E402
import test_wp_res_001_experiment_runner as base_tests  # noqa: E402
from research_governance.experiment_runner import (  # noqa: E402
    execute_experiment_definition,
)
from research_governance.governance import content_sha256  # noqa: E402
from research_governance.reproduction import compare_runs, main  # noqa: E402

write_fixture = base_tests.write_experiment_fixture


def _run(bundle: Path, out: Path, run_id: str) -> Path:
    execute_experiment_definition(bundle, output_dir=out, run_id=run_id, repo_root=None)
    run_dir = out / run_id
    # A real run records git state; the fixture runs outside a checkout.
    path = run_dir / "run-manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["working_tree_clean"] = True
    manifest["code_revision"] = "a" * 40
    manifest["manifest_sha256"] = content_sha256(manifest, "manifest_sha256")
    path.chmod(0o644)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return run_dir


@pytest.fixture
def runs(tmp_path: Path) -> tuple[Path, Path]:
    bundle = write_fixture(tmp_path / "bundle")
    return _run(bundle, tmp_path / "a", "orig-1"), _run(
        bundle, tmp_path / "b", "repro-1"
    )


def _rewrite(run_dir: Path, change: Callable[[dict[str, Any]], None]) -> None:
    path = run_dir / "run-manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    change(manifest)
    manifest["manifest_sha256"] = content_sha256(manifest, "manifest_sha256")
    path.write_text(json.dumps(manifest), encoding="utf-8")


def test_identical_runs_reproduce(runs: tuple[Path, Path]) -> None:
    report = compare_runs(*runs)
    assert report["result"] == "REPRODUCED", report["findings"]
    assert report["artifacts_compared"] == ["lane-summary.json"]
    assert report["original"]["operator"] == report["reproduction"]["operator"]
    assert report["non_owner"] is False


def test_same_owner_is_not_a_non_owner_reproduction(runs: tuple[Path, Path]) -> None:
    report = compare_runs(*runs, require_non_owner=True)
    assert report["result"] == "NOT_REPRODUCED"
    assert any("not a non-owner reproduction" in f for f in report["findings"])


def test_different_owner_counts_as_non_owner(
    runs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    owners = {
        runs[0] / "run-manifest.json": "yavuz",
        runs[1] / "run-manifest.json": "asrin",
    }

    def owner(path: Path) -> str:
        return owners[path]

    monkeypatch.setattr(reproduction, "_owner", owner)
    report = compare_runs(*runs, require_non_owner=True)
    assert report["result"] == "REPRODUCED" and report["non_owner"] is True
    assert report["reproduction"]["operator"] == "asrin"


@pytest.mark.parametrize(
    ("field", "value", "fragment"),
    [
        ("seeds", [1], "identity field differs: seeds"),
        ("release_manifest_sha256", "0" * 64, "release_manifest_sha256"),
        ("code_revision", "b" * 40, "code_revision"),
        ("status", "FAILED", "reproduction: status FAILED"),
        ("working_tree_clean", False, "working tree not recorded clean"),
        ("hardware_profile_binding", {"id": "HP-X"}, "hardware_profile_binding"),
    ],
)
def test_identity_differences_are_findings(
    runs: tuple[Path, Path], field: str, value: object, fragment: str
) -> None:
    def change(manifest: dict[str, Any]) -> None:
        manifest[field] = value

    _rewrite(runs[1], change)
    report = compare_runs(*runs)
    assert report["result"] == "NOT_REPRODUCED"
    assert any(fragment in f for f in report["findings"]), report["findings"]


def test_tampered_manifest_or_artifact_is_detected(runs: tuple[Path, Path]) -> None:
    path = runs[1] / "run-manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["lane"] = "OTHER"  # digest not recomputed
    path.write_text(json.dumps(manifest), encoding="utf-8")
    report = compare_runs(*runs)
    assert "reproduction: manifest_sha256 does not verify" in report["findings"]

    artifact = runs[0] / "lane-summary.json"
    artifact.chmod(0o644)
    artifact.write_text("{}", encoding="utf-8")
    report = compare_runs(*runs)
    assert "artifact differs or missing: lane-summary.json" in report["findings"]


def test_missing_artifact_and_path_escape_are_missing(runs: tuple[Path, Path]) -> None:
    def escape(manifest: dict[str, Any]) -> None:
        manifest["outputs"]["artifact_files"] = ["lane-summary.json", "../escape.json"]

    _rewrite(runs[0], escape)
    _rewrite(runs[1], escape)
    (runs[0].parent / "escape.json").write_text("{}", encoding="utf-8")
    report = compare_runs(*runs)
    assert "artifact differs or missing: ../escape.json" in report["findings"]


def test_cli_exit_codes(runs: tuple[Path, Path], tmp_path: Path) -> None:
    out = tmp_path / "check.json"
    assert main([str(runs[0]), str(runs[1]), "--out", str(out)]) == 0
    assert (
        json.loads(out.read_text(encoding="utf-8"))["schema"]
        == "cap.reproduction-check/v1"
    )
    assert main([str(runs[0]), str(runs[1]), "--require-non-owner"]) == 1
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main([str(runs[0]), str(empty)]) == 2


def test_owner_comes_from_the_file_system(runs: tuple[Path, Path]) -> None:
    import pwd

    expected = pwd.getpwuid(os.stat(runs[0] / "run-manifest.json").st_uid).pw_name
    assert compare_runs(*runs)["original"]["operator"] == expected
    assert shutil.which("python3") is not None
