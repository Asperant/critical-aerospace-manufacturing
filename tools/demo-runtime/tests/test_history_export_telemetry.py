"""WP-SIM-007 telemetry for the Core-bound v3 and M2 cohort export CLIs."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

import pytest
from cap_demo_runtime import core_history_export_cli as v3_cli
from cap_demo_runtime import m2_cohort_export as m2_cli
from cap_demo_runtime.history_seed import ensure_independent_history_cohort_seed
from manufacturing_core.identity_snapshot_v1 import (
    SimulatorIdentitySnapshotRequestV1,
    SimulatorIdentitySnapshotV1,
)
from manufacturing_simulator.serialization import canonical_bytes
from test_m2_cohort_export import _CoreSnapshotAdapter, _Repo

SENSITIVE = "https://svc:hunter2@core.invalid/identity?token=abc"


def _v3_argv(output: Path) -> list[str]:
    return [
        "export",
        "--scenario-id=scenario",
        "--scenario-version=1.0.0",
        "--seed-set-id=seeds",
        "--seed-set-version=1.0.0",
        "--core-order-id=ORDER-SENTINEL",
        f"--core-url={SENSITIVE}",
        f"--output-dir={output}",
    ]


def _bundle() -> dict[str, Any]:
    return {
        "schema_version": "simulator.operational-history-export.v3",
        "provenance_class": "SYNTHETIC",
        "oracle_data_included": False,
        "event_history_sha256": "a" * 64,
        "core_binding_status": "BOUND",
        "runs": [],
        "records": [{"event_index": 0, "payload": "RECORD-SENTINEL"}],
    }


def _export_log(stderr: str) -> dict[str, Any]:
    for text in ("hunter2", "core.invalid", "SENTINEL"):
        assert text not in "".join(
            line for line in stderr.splitlines() if line.startswith("{")
        )
    logs = [
        json.loads(line)
        for line in stderr.splitlines()
        if line.startswith("{") and "simulator.history_export" in line
    ]
    assert len(logs) == 1
    assert len(logs[0]["correlation_id"]) == 32
    return logs[0]


def _fake_export(**_: Any) -> dict[str, Any]:
    logging.getLogger("httpx").info("HTTP Request: GET %s", SENSITIVE)
    return _bundle()


@pytest.fixture(autouse=True)
def _environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CAP_ENVIRONMENT_CLASS", "OTEL_EXPORTER_OTLP_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(v3_cli, "simulator_identity_core_credentials", lambda: None)
    monkeypatch.setattr(m2_cli, "simulator_identity_core_credentials", lambda: None)


def test_v3_cli_success_is_logged_without_changing_serialized_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(v3_cli, "export_bundle", _fake_export)
    monkeypatch.setattr(sys, "argv", _v3_argv(tmp_path / "out"))

    assert v3_cli.main() == 0

    captured = capsys.readouterr()
    log = _export_log(captured.err)
    assert log["severity"] == "INFO"
    assert log["attributes"]["export_path"] == "core_v3"
    assert log["attributes"]["outcome"] == "SUCCEEDED"
    assert log["attributes"]["event_count"] == 1
    assert log["attributes"]["duration_ms"] >= 0
    assert json.loads(captured.out)["event_count"] == 1
    expected = _bundle()
    record = expected.pop("records")[0]
    assert (tmp_path / "out" / "events.jsonl").read_bytes() == (
        canonical_bytes(record) + b"\n"
    )
    assert (tmp_path / "out" / "manifest.json").read_bytes() == (
        canonical_bytes(expected) + b"\n"
    )


def test_v3_cli_write_failure_is_logged_with_count_and_keeps_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    output = tmp_path / "out"
    output.mkdir()
    (output / "events.jsonl").write_bytes(b"existing")
    monkeypatch.setattr(v3_cli, "export_bundle", _fake_export)
    monkeypatch.setattr(sys, "argv", _v3_argv(output))

    with pytest.raises(SystemExit) as exit_info:
        v3_cli.main()

    assert exit_info.value.code == 2
    log = _export_log(capsys.readouterr().err)
    assert log["error_code"] == "SIMULATOR_HISTORY_EXPORT_ERROR"
    assert log["attributes"]["outcome"] == "FAILED"
    assert log["attributes"]["event_count"] == 1
    assert (output / "events.jsonl").read_bytes() == b"existing"
    assert not (output / "manifest.json").exists()


def test_v3_cli_unexpected_error_propagates_and_its_message_is_not_logged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail(**_: Any) -> dict[str, Any]:
        raise KeyError(SENSITIVE)

    monkeypatch.setattr(v3_cli, "export_bundle", fail)
    monkeypatch.setattr(sys, "argv", _v3_argv(tmp_path / "out"))

    with pytest.raises(KeyError):
        v3_cli.main()

    log = _export_log(capsys.readouterr().err)
    assert log["attributes"]["outcome"] == "FAILED"
    assert log["attributes"]["event_count"] == 0


class _Source(_CoreSnapshotAdapter):
    def __init__(self) -> None:
        repo = _Repo()
        ensure_independent_history_cohort_seed(repo)
        super().__init__(repo)

    def query(
        self, request: SimulatorIdentitySnapshotRequestV1
    ) -> SimulatorIdentitySnapshotV1:
        logging.getLogger("httpx").info("HTTP Request: GET %s", SENSITIVE)
        return super().query(request)

    def close(self) -> None:
        return None


def test_m2_cli_invalid_seed_set_raises_and_is_logged_without_a_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    constructed: list[dict[str, Any]] = []
    monkeypatch.setattr(
        m2_cli,
        "CoreIdentitySnapshotHttpSource",
        lambda **kwargs: constructed.append(kwargs),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["export", "--seed-set-id=SEED-SENTINEL", f"--output-root={tmp_path / 'out'}"],
    )

    with pytest.raises(m2_cli.ScenarioLibraryError):
        m2_cli.main()

    log = _export_log(capsys.readouterr().err)
    assert log["error_code"] == "SIMULATOR_HISTORY_EXPORT_ERROR"
    assert log["attributes"]["outcome"] == "FAILED"
    assert "unknown SeedSet" not in json.dumps(log)
    assert constructed == []


def test_m2_cli_logs_success_then_failure_with_distinct_correlation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = _Source()
    monkeypatch.setattr(m2_cli, "CoreIdentitySnapshotHttpSource", lambda **_: source)
    output = tmp_path / "cohorts"
    monkeypatch.setattr(
        sys,
        "argv",
        ["export", "--cohort-count=5", f"--output-root={output}"],
    )

    assert m2_cli.main() == 0
    success = _export_log(capsys.readouterr().err)
    written = {p: p.read_bytes() for p in output.rglob("*") if p.is_file()}
    events = [p for p in written if p.name == "events.jsonl"]
    assert success["attributes"]["export_path"] == "m2_cohort"
    assert success["attributes"]["outcome"] == "SUCCEEDED"
    assert success["attributes"]["event_count"] == sum(
        len(written[p].splitlines()) for p in events
    )

    with pytest.raises(SystemExit):
        m2_cli.main()
    failure = _export_log(capsys.readouterr().err)
    assert failure["attributes"]["outcome"] == "FAILED"
    assert failure["attributes"]["event_count"] == success["attributes"]["event_count"]
    assert failure["correlation_id"] != success["correlation_id"]
    assert {p: p.read_bytes() for p in output.rglob("*") if p.is_file()} == written
