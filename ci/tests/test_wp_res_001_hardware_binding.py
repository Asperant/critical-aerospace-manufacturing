"""WP-RES-001 / FR-PLAT-010: HardwareProfile and WorkloadProfile binding of runs."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_wp_plat_005_formal_binding as plat005  # noqa: E402
import test_wp_res_001_experiment_runner as base_tests  # noqa: E402
from research_governance.experiment_runner import (  # noqa: E402
    ExperimentRunnerError,
    bind_hardware_profile,
    execute_experiment_definition,
    is_formal_run,
    main,
)
from research_governance.governance import content_sha256  # noqa: E402

_write_experiment_fixture = base_tests.write_experiment_fixture
RECORDS = ROOT / "tools" / "profiles" / "records"
HP = json.loads((RECORDS / "HP-AILAB-01.json").read_text(encoding="utf-8"))


def same_host() -> dict[str, Any]:
    return dict(HP["host"])


def other_host() -> dict[str, Any]:
    return {**HP["host"], "logical_cpus": 64}


def _formal(root: Path, environment_class: str = "EVALUATION") -> Path:
    definition = _write_experiment_fixture(root)
    env_path = root / "env.json"
    env = json.loads(env_path.read_text(encoding="utf-8"))
    env["environment_class"] = environment_class
    env["content_sha256"] = content_sha256(env, "content_sha256")
    env_path.write_text(json.dumps(env, indent=2, sort_keys=True), encoding="utf-8")
    return definition


@pytest.mark.parametrize(
    ("environment", "partition", "formal"),
    [
        ({"environment_class": "EVALUATION"}, "DEVELOPMENT", True),
        ({"environment_class": "demo"}, "CALIBRATION", True),
        ({"environment_class": "INTEGRATION"}, "DEVELOPMENT", False),
        ({"profile": "evaluation"}, "DEVELOPMENT", False),  # a name is not a class
        ({}, "FINAL_TEST", True),
    ],
)
def test_formal_runs_are_evaluation_demo_or_final(
    environment: dict[str, str], partition: str, formal: bool
) -> None:
    assert is_formal_run(environment, partition) is formal


def test_formal_run_without_hardware_binding_does_not_start(tmp_path: Path) -> None:
    definition = _formal(tmp_path / "bundle")
    with pytest.raises(
        ExperimentRunnerError, match="requires an accepted HardwareProfile"
    ):
        execute_experiment_definition(
            definition, output_dir=tmp_path / "runs", run_id="r1"
        )
    assert not (tmp_path / "runs" / "r1").exists()


def test_formal_run_binds_accepted_profile_and_workload(tmp_path: Path) -> None:
    # WP-PLAT-005: a formal run also needs an exact release + environment binding.
    definition, checkout, _ = plat005.bound_bundle(tmp_path, environment_class="DEMO")
    manifest = execute_experiment_definition(
        definition,
        output_dir=tmp_path / "runs",
        run_id="r1",
        repo_root=checkout,
        hardware_profile_id="HP-AILAB-01",
        workload_profile_id="WP-NORMAL",
        host_observer=same_host,
        security_negative_report=tmp_path / "negative.json",
    )
    binding = manifest["hardware_profile_binding"]
    assert binding["id"] == "HP-AILAB-01" and binding["host_check"] == "MATCH"
    assert len(binding["record_sha256"]) == 64
    assert manifest["workload_profile"] == "WP-NORMAL"
    assert manifest["manifest_sha256"] == content_sha256(manifest, "manifest_sha256")
    stored = json.loads(
        (tmp_path / "runs" / "r1" / "run-manifest.json").read_text("utf-8")
    )
    assert stored["hardware_profile_binding"] == binding


def test_unbound_development_run_keeps_its_previous_shape(tmp_path: Path) -> None:
    definition = _write_experiment_fixture(tmp_path / "bundle")
    manifest = execute_experiment_definition(
        definition, output_dir=tmp_path / "runs", run_id="r1"
    )
    assert "hardware_profile_binding" not in manifest
    assert "workload_profile" not in manifest


def test_host_mismatch_fails_closed(tmp_path: Path) -> None:
    definition = _formal(tmp_path / "bundle")
    with pytest.raises(ExperimentRunnerError, match="host MISMATCH"):
        execute_experiment_definition(
            definition,
            output_dir=tmp_path / "runs",
            run_id="r1",
            hardware_profile_id="HP-AILAB-01",
            host_observer=other_host,
        )
    assert not (tmp_path / "runs" / "r1").exists()


def test_unreadable_host_is_unknown_not_match() -> None:
    def broken() -> dict[str, Any]:
        raise OSError("no /proc")

    with pytest.raises(ExperimentRunnerError, match="host check UNKNOWN"):
        bind_hardware_profile("HP-AILAB-01", observe=broken)


def test_non_accepted_or_unknown_profiles_are_rejected(tmp_path: Path) -> None:
    records = tmp_path / "records"
    records.mkdir()
    (records / "HP-AILAB-01.json").write_text(
        json.dumps({**HP, "status": "PROPOSED"}), encoding="utf-8"
    )
    (records / "WP-NORMAL.json").write_text(
        json.dumps(
            {
                "schema": "cap.workload-profile/v1",
                "id": "WP-NORMAL",
                "status": "RETIRED",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ExperimentRunnerError, match="not ACCEPTED"):
        bind_hardware_profile("HP-AILAB-01", records_dir=records, observe=same_host)
    with pytest.raises(ExperimentRunnerError, match="not a profile record"):
        bind_hardware_profile("HP-NOPE", observe=same_host)
    definition = _write_experiment_fixture(tmp_path / "bundle")
    with pytest.raises(
        ExperimentRunnerError, match="WP-NORMAL: not a canonical record"
    ):
        execute_experiment_definition(
            definition,
            output_dir=tmp_path / "runs",
            run_id="r1",
            workload_profile_id="WP-NORMAL",
            profile_records_dir=records,
        )


def test_cli_refuses_formal_run_without_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    definition = _formal(tmp_path / "bundle")
    code = main(
        ["run", "--definition", str(definition), "--output-dir", str(tmp_path / "runs")]
    )
    assert code == 2
    assert "requires an accepted HardwareProfile" in capsys.readouterr().err
