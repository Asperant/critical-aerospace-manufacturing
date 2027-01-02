"""WP-PERF-006 command line over the raw workload measurement.

The run description below is a unit-test fixture, not a profile or a benchmark input.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import manufacturing_scheduler.measurement as measurement
import pytest
from manufacturing_scheduler.workload import build_workload
from scheduler_evaluation.workload_cli import INPUT_SCHEMA_VERSION, main
from scheduler_evaluation.workload_run import NOT_CLAIMED
from test_replanning import policy
from test_workload import config


def description() -> dict[str, Any]:
    stated = asdict(policy())
    stated["accepted"] = sorted(stated["accepted"])
    return {
        "schema_version": INPUT_SCHEMA_VERSION,
        "workloads": [{"seed": 1, "config": asdict(config())}],
        "policy": stated,
        "scale": "SP-NORMAL",
        "repeats": 2,
        "environment": {"host": "unit test, no hardware profile"},
    }


def invoke(folder: Path, content: object, name: str = "record") -> tuple[int, Path]:
    source, target = folder / f"{name}.input.json", folder / f"{name}.json"
    text = content if isinstance(content, str) else json.dumps(content)
    source.write_text(text, encoding="utf-8")
    return main([str(source), str(target)]), target


def refuse_solve(*_args: Any, **_options: Any) -> Any:
    raise AssertionError("the solver ran for a rejected input")


def test_an_explicit_input_yields_a_labelled_record_with_provenance(
    tmp_path: Path,
) -> None:
    code, target = invoke(tmp_path, description())
    assert code == 0
    record = json.loads(target.read_text(encoding="utf-8"))
    source = (tmp_path / "record.input.json").read_bytes()
    assert record["input_file_sha256"] == hashlib.sha256(source).hexdigest()
    assert record["record_class"] == "RAW_UNACCEPTED"
    assert record["workload_class"] == "SYNTHETIC_DEVELOPMENT"
    assert record["not_claimed"] == list(NOT_CLAIMED)
    assert record["workloads"][0]["workload_id"] == (
        build_workload(config(), 1).workload_id
    )
    raw = record["measurement"]
    assert raw["independent_validation"] == "NOT_RUN"
    assert raw["operator_environment"] == description()["environment"]
    assert raw["repeats"] == 2 and record["accounting"]["runs"] == 2
    assert raw["seed"] == policy().solver.random_seed
    assert raw["input"]["policy"]["policy_id"] == "dev-replan"
    assert len(raw["source"]["package_sha256"]) == 64


def test_the_same_input_differs_only_in_wall_time(tmp_path: Path) -> None:
    records = []
    for name in ("first", "again"):
        code, target = invoke(tmp_path, description(), name)
        assert code == 0
        record = json.loads(target.read_text(encoding="utf-8"))
        for run in record["measurement"]["runs"]:
            assert run.pop("wall_time_ms") >= 0
        records.append(record)
    assert records[0] == records[1]


def changed(path: tuple[str | int, ...], value: object) -> dict[str, Any]:
    result = copy.deepcopy(description())
    target: Any = result
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return result


def without(path: tuple[str | int, ...]) -> dict[str, Any]:
    result = copy.deepcopy(description())
    target: Any = result
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return result


CONFIG = ("workloads", 0, "config")
BAD_INPUTS: dict[str, object] = {
    "not JSON": "{",
    "nested too deeply": "[" * 100_000,
    "not an object": "[]",
    "duplicate field": json.dumps(description())[:-1] + ', "repeats": 1}',
    "NaN": changed(("policy", "solver", "time_limit_seconds"), float("nan")),
    **{f"no {name}": without((name,)) for name in description()},
    "no seed": without(("workloads", 0, "seed")),
    "no composition field": without((*CONFIG, "lots")),
    "no policy field": without(("policy", "cadence_ticks")),
    "no solver field": without(("policy", "solver", "random_seed")),
    "unknown field": changed(("extra",), 1),
    "unknown config field": changed((*CONFIG, "extra"), 1),
    "other schema": changed(("schema_version",), "v0"),
    "no workloads": changed(("workloads",), []),
    "repeated workload": changed(("workloads",), description()["workloads"] * 2),
    "bad seed": changed(("workloads", 0, "seed"), "1"),
    "bad composition": changed((*CONFIG, "tools"), 51),
    "bad scale": changed(("scale",), "SP-HUGE"),
    "mismatched scale": changed(("scale",), "SP-STRESS"),
    "bad mode": changed(("policy", "solver", "mode"), "FAST"),
    "bad budget": changed(("policy", "solver", "time_limit_seconds"), 0),
    "unsafe triggers": changed(("policy", "accepted"), []),
    "triggers not a list": changed(("policy", "accepted"), "MATERIAL_HELD"),
    "repeated trigger": changed(
        ("policy", "accepted"), description()["policy"]["accepted"] * 2
    ),
    "no repeats": changed(("repeats",), 0),
    "empty environment": changed(("environment",), {}),
    "non-text environment": changed(("environment",), {"cpus": 8}),
}


@pytest.mark.parametrize("name", list(BAD_INPUTS))
def test_a_malformed_or_incomplete_input_is_rejected_before_solving(
    name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(measurement, "_observe", refuse_solve)
    code, target = invoke(tmp_path, BAD_INPUTS[name])
    assert code == 2 and not target.exists()
    assert capsys.readouterr().err.startswith("error: ")


def test_a_missing_input_or_unusable_output_stops_before_solving(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(measurement, "_observe", refuse_solve)
    assert main([str(tmp_path / "absent.json"), str(tmp_path / "out.json")]) == 2
    assert not (tmp_path / "out.json").exists()
    kept = tmp_path / "record.json"
    kept.write_text("earlier evidence", encoding="utf-8")
    assert invoke(tmp_path, description())[0] == 2
    assert kept.read_text(encoding="utf-8") == "earlier evidence"
    source = tmp_path / "record.input.json"
    assert main([str(source), str(tmp_path / "no-dir" / "out.json")]) == 2


def test_a_failed_write_leaves_no_partial_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = Path.open

    def full_disk(path: Path, mode: str = "r", *args: Any, **options: Any) -> Any:
        stream = opened(path, mode, *args, **options)
        if mode == "x":
            write = stream.write

            def fail(text: str) -> int:
                write(text[:10])
                raise OSError("no space left on device")

            monkeypatch.setattr(stream, "write", fail)
        return stream

    monkeypatch.setattr(Path, "open", full_disk)
    code, target = invoke(tmp_path, description())
    assert code == 2 and not target.exists()
