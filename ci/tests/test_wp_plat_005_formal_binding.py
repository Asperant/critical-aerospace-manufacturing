"""WP-PLAT-005 / FR-PLAT-010: formal runs bind an exact release and environment."""

# pyright: reportMissingImports=false, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools" / "release" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_wp_res_001_experiment_runner as base_tests  # noqa: E402
from cap_release.environment import (  # noqa: E402
    build_environment_manifest,
    expected_services,
)
from cap_release.manifest import build_manifest  # noqa: E402
from cap_release.registry import load_registry  # noqa: E402
from research_governance.experiment_runner import (  # noqa: E402
    ExperimentRunnerError,
    execute_experiment_definition,
)

RECORDS = ROOT / "tools" / "profiles" / "records"
HP = json.loads((RECORDS / "HP-AILAB-01.json").read_text(encoding="utf-8"))
DIGEST = "sha256:" + "a" * 64


def same_host() -> dict[str, Any]:
    return dict(HP["host"])


def git_checkout(path: Path) -> str:
    path.mkdir(parents=True)

    def git(*args: str) -> str:
        return subprocess.run(
            [
                "git",
                "-C",
                str(path),
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.invalid",
                *args,
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-q")
    (path / "README").write_text("checkout\n", encoding="utf-8")
    git("add", "README")
    git("commit", "-q", "-m", "release")
    return git("rev-parse", "HEAD")


def release_for(commit: str) -> dict[str, Any]:
    registry = load_registry(ROOT)
    return build_manifest(
        ROOT,
        registry,
        {image.name: DIGEST for image in registry.images},
        commit=commit,
        run_id=7,
        run_attempt=1,
        run_url="https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/7",
        created_at=dt.datetime(2026, 12, 26, tzinfo=dt.UTC),
    )


def environment_for(release: dict[str, Any], **changes: Any) -> dict[str, Any]:
    registry = load_registry(ROOT)
    values: dict[str, Any] = {
        "environment_id": "evaluation",
        "environment_class": "EVALUATION",
        "runtime_profile": "full",
        "host": "ailab",
        "hardware_profile_id": "HP-AILAB-01",
        "release": release,
        "registry": registry,
        "observed": expected_services(registry, release),
        "unhealthy": [],
        "generated_at": "2026-12-26T10:00:00Z",
    }
    values.update(changes)
    return build_environment_manifest(**values)


def bound_bundle(
    tmp_path: Path,
    *,
    release_change: Callable[[dict[str, Any]], None] | None = None,
    **environment_changes: Any,
) -> tuple[Path, Path, dict[str, Any]]:
    """A formal experiment bundle whose manifests bind the checkout's commit."""
    checkout = tmp_path / "checkout"
    commit = git_checkout(checkout)
    definition = base_tests.write_experiment_fixture(tmp_path / "bundle")
    release = release_for(commit)
    if release_change is not None:
        release_change(release)
    environment = environment_for(release_for(commit), **environment_changes)
    (definition.parent / "release.json").write_text(
        json.dumps(release), encoding="utf-8"
    )
    (definition.parent / "env.json").write_text(
        json.dumps(environment), encoding="utf-8"
    )
    return definition, checkout, release


def run(
    definition: Path, checkout: Path, tmp_path: Path, **kwargs: Any
) -> dict[str, Any]:
    return execute_experiment_definition(
        definition,
        output_dir=tmp_path / "runs",
        run_id="r1",
        repo_root=checkout,
        hardware_profile_id=kwargs.pop("hardware_profile_id", "HP-AILAB-01"),
        workload_profile_id="WP-NORMAL",
        host_observer=same_host,
        **kwargs,
    )


def test_formal_run_binds_release_environment_and_hardware(tmp_path: Path) -> None:
    definition, checkout, release = bound_bundle(tmp_path)
    manifest = run(definition, checkout, tmp_path)
    assert manifest["release_manifest_id"] == release["release_id"]
    assert manifest["environment_manifest_id"] == "evaluation"
    assert manifest["code_revision"] == release["source"]["commit"]
    assert manifest["working_tree_clean"] is True
    assert manifest["hardware_profile_binding"]["id"] == "HP-AILAB-01"


def refused(
    tmp_path: Path, definition: Path, checkout: Path, match: str, **kwargs: Any
) -> None:
    with pytest.raises(ExperimentRunnerError, match=match):
        run(definition, checkout, tmp_path, **kwargs)
    assert not (tmp_path / "runs" / "r1").exists()


def test_dirty_tree_is_refused(tmp_path: Path) -> None:
    definition, checkout, _ = bound_bundle(tmp_path)
    (checkout / "patch").write_text("local change\n", encoding="utf-8")
    refused(tmp_path, definition, checkout, "working tree is not clean")


def test_release_of_other_code_is_refused(tmp_path: Path) -> None:
    def other_commit(release: dict[str, Any]) -> None:
        release["source"]["commit"] = "e" * 40

    definition, checkout, _ = bound_bundle(tmp_path, release_change=other_commit)
    refused(tmp_path, definition, checkout, "is not the release commit")


def test_tag_only_image_reference_is_refused(tmp_path: Path) -> None:
    def tagged(release: dict[str, Any]) -> None:
        image = release["service_images"][0]
        image["reference"] = image["repository"] + ":latest"

    definition, checkout, _ = bound_bundle(tmp_path, release_change=tagged)
    refused(tmp_path, definition, checkout, "release manifest: .*digest")


def test_environment_drift_is_refused(tmp_path: Path) -> None:
    definition, checkout, _ = bound_bundle(tmp_path, observed={})
    refused(tmp_path, definition, checkout, "drifts from desired")


def test_unhealthy_environment_is_refused(tmp_path: Path) -> None:
    definition, checkout, _ = bound_bundle(tmp_path, unhealthy=["core=starting"])
    refused(tmp_path, definition, checkout, "health is not HEALTHY")


def test_environment_on_other_hardware_is_refused(tmp_path: Path) -> None:
    definition, checkout, _ = bound_bundle(tmp_path, hardware_profile_id=None)
    refused(tmp_path, definition, checkout, "run binds HP-AILAB-01")


def test_no_checkout_means_unknown_revision_and_refusal(tmp_path: Path) -> None:
    definition, _, _ = bound_bundle(tmp_path)
    with pytest.raises(ExperimentRunnerError, match="code revision UNKNOWN"):
        execute_experiment_definition(
            definition,
            output_dir=tmp_path / "runs",
            run_id="r1",
            hardware_profile_id="HP-AILAB-01",
            host_observer=same_host,
        )
