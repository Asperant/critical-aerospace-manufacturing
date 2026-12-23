from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from cap_demo_runtime import av_scenarios


def test_source_revision_uses_immutable_runtime_build_sha(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAP_DEMO_SOURCE_SHA", "A" * 40)

    assert av_scenarios._source_revision() == "a" * 40


def test_source_revision_falls_back_to_git_head(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CAP_DEMO_SOURCE_SHA", raising=False)
    observed: dict[str, object] = {}

    def run(command: list[str], **kwargs: object) -> SimpleNamespace:
        observed["command"] = command
        observed.update(kwargs)
        return SimpleNamespace(stdout="b" * 40 + "\n")

    monkeypatch.setattr(av_scenarios.subprocess, "run", run)

    assert av_scenarios._source_revision() == "b" * 40
    assert observed["command"] == ["git", "rev-parse", "--verify", "HEAD"]
    assert observed["check"] is True
    assert observed["timeout"] == 5


def test_invalid_configured_revision_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAP_DEMO_SOURCE_SHA", "main")

    with pytest.raises(av_scenarios.ScenarioFailure, match="full 40-character Git SHA"):
        av_scenarios._source_revision()


def test_missing_git_revision_fails_closed_with_runtime_binding_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CAP_DEMO_SOURCE_SHA", raising=False)

    def fail(*args: object, **kwargs: object) -> None:
        raise subprocess.CalledProcessError(128, "git rev-parse")

    monkeypatch.setattr(av_scenarios.subprocess, "run", fail)

    with pytest.raises(av_scenarios.ScenarioFailure, match="CAP_DEMO_SOURCE_SHA"):
        av_scenarios._source_revision()


def test_scenario_manifest_binds_resolved_revision() -> None:
    manifest = av_scenarios._manifest_base("AV-SCEN-01", "run-1", "slice", "c" * 40)

    assert manifest["source_main_sha"] == "c" * 40
    assert manifest["scope_level"] == "COMPONENT_SLICE"
    assert manifest["full_scope"] is False
    assert manifest["acceptance_claim"] == "NONE"


def test_component_slice_success_is_never_reported_as_scenario_acceptance() -> None:
    result = av_scenarios._slice_result([{"passed": True}])

    assert result == {
        "status": "PARTIAL",
        "slice_status": "PASS",
        "full_scope": False,
        "acceptance_claim": "NONE",
    }


def test_component_slice_failure_stays_failed() -> None:
    result = av_scenarios._slice_result([{"passed": True}, {"passed": False}])

    assert result["status"] == "FAIL"
    assert result["slice_status"] == "FAIL"
    assert result["full_scope"] is False


def test_successful_component_slice_exits_successfully_without_claiming_full_pass(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    expected = {
        "status": "PARTIAL",
        "slice_status": "PASS",
        "full_scope": False,
        "acceptance_claim": "NONE",
    }
    written: list[dict[str, object]] = []
    monkeypatch.setattr(av_scenarios, "_source_revision", lambda: "d" * 40)
    monkeypatch.setattr(av_scenarios, "run_av01", lambda *_args: expected)
    monkeypatch.setattr(
        av_scenarios, "_write_json", lambda _path, payload: written.append(payload)
    )

    status = av_scenarios.main(
        [
            "AV-SCEN-01",
            "--run-id",
            "unit-run",
            "--output",
            str(tmp_path / "report.json"),
        ]
    )

    assert status == 0
    assert written == [expected]
    assert written[0]["status"] == "PARTIAL"
    assert written[0]["acceptance_claim"] == "NONE"
