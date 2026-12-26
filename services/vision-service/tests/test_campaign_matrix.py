"""TEST-VDATA-005-001: the CHG-105 campaign matrix and the runner's expansion of it.

The trainers need torch/OpenCV and run on the training host; CI checks that the
committed matrix parses without stray keys, that every executable row maps to an
implemented trainer, and that the seed protocol and splits stay as approved.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

SERVICE = Path(__file__).resolve().parents[1]
MATRIX = SERVICE / "experiments" / "vdata005-campaign.yaml"
TRAINING = SERVICE / "training"
ROW_KEYS = {
    "id",
    "task",
    "role",
    "model",
    "res",
    "est_gpu_h",
    "vram_gb",
    "priority",
    "status",
    "note",
    "trainer",
    "trainer_models",
}


@pytest.fixture(scope="module")
def matrix() -> dict[str, Any]:
    return yaml.safe_load(MATRIX.read_text())


@pytest.fixture(scope="module")
def campaign() -> Any:
    spec = importlib.util.spec_from_file_location("campaign", TRAINING / "campaign.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["campaign"] = module
    spec.loader.exec_module(module)
    return module


def _dict_keys(path: Path, name: str) -> set[str]:
    """Keys of a module-level dict literal, read without importing torch/OpenCV."""
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.Assign):
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name) and target.id == name:
            assert isinstance(value, ast.Dict)
            return {k.value for k in value.keys if isinstance(k, ast.Constant)}
    raise AssertionError(f"{name} not found in {path.name}")


def _choices(path: Path) -> set[str]:
    for node in ast.walk(ast.parse(path.read_text())):
        if (
            isinstance(node, ast.keyword)
            and node.arg == "choices"
            and isinstance(node.value, ast.List)
        ):
            return {e.value for e in node.value.elts if isinstance(e, ast.Constant)}
    raise AssertionError(f"no choices in {path.name}")


def test_rows_parse_without_stray_keys(matrix: dict[str, Any]) -> None:
    ids = [row["id"] for row in matrix["experiments"]]
    assert len(ids) == len(set(ids))
    for row in matrix["experiments"]:
        assert set(row) <= ROW_KEYS, (row["id"], set(row) - ROW_KEYS)
        assert isinstance(row["model"], str | list)
    for row in matrix["excluded"]:
        assert set(row) <= {"model", "reason"}


def test_trainer_rows_map_to_implemented_models(matrix: dict[str, Any]) -> None:
    known_by_trainer = {
        "torch": _dict_keys(TRAINING / "nets.py", "MODELS"),
        "classical": _choices(TRAINING / "classical.py"),
        "anomaly": _choices(TRAINING / "anomaly_train.py"),
    }
    for row in matrix["experiments"]:
        trainer = row.get("trainer")
        if trainer is None:
            assert "trainer_models" not in row
            continue
        assert trainer in known_by_trainer, row["id"]
        known = known_by_trainer[trainer]
        assert row["trainer_models"] and set(row["trainer_models"]) <= known, row["id"]


def test_expansion_runs_every_implemented_row(
    matrix: dict[str, Any], campaign: Any
) -> None:
    runs = campaign.expand(matrix, "screen", None)
    assert {r["seed"] for r in runs} == set(matrix["seed_protocol"]["screen"])
    by_row: dict[str, list[dict[str, Any]]] = {}
    for run in runs:
        by_row.setdefault(run["row"], []).append(run)
    for row in matrix["experiments"]:
        executable = {r["executable"] for r in by_row[row["id"]]}
        if (
            row.get("trainer")
            or row["task"] in campaign.TASKS
            and all(campaign._supported(m) for m in campaign._models(row))
        ):
            assert executable == {True}, row["id"]
    assert {r["model"] for r in by_row["T1-CDN"]} == {"cdn", "cdn-noclassic"}
    assert all(r["trainer"] == "classical" for r in by_row["T1-PRIOR"])
    assert {r["model"] for r in by_row["T4-PC"]} == {"patchcore"}
    assert all(r["executable"] for r in by_row["T4-EAD"])


def test_seed_protocol_and_splits_stay_approved(matrix: dict[str, Any]) -> None:
    seeds = matrix["seed_protocol"]
    assert seeds["screen"] == [20261207]
    assert set(seeds["screen"]) < set(seeds["shortlist"]) < set(seeds["final"])
    assert len(seeds["final"]) >= 5  # RQ-4: at least five seeds for the final models
    assert matrix["splits"] and all(str(s).endswith("@2") for s in matrix["splits"])


def test_interrupted_attempt_is_set_aside_not_deleted(
    campaign: Any, tmp_path: Path
) -> None:
    run = {"key": "R|m|256|1", "row": "R", "model": "m", "res": 256, "seed": 1}
    old = tmp_path / "runs" / "R-m-256-s1"
    old.mkdir(parents=True)
    (old / "partial.txt").write_text("x")
    campaign._set_aside(tmp_path, run, None)
    assert not old.exists()
    moved = list((tmp_path / "runs" / "_interrupted").iterdir())
    assert len(moved) == 1 and (moved[0] / "partial.txt").read_text() == "x"
    entry = campaign._ledger(tmp_path)["R|m|256|1"]
    assert entry["status"] == "INTERRUPTED" and entry["previous_status"] is None
    campaign._set_aside(tmp_path, run, None)  # nothing left to move: no new entry
    assert len((tmp_path / "ledger.jsonl").read_text().splitlines()) == 1
    old.mkdir()
    campaign._set_aside(tmp_path, run, "TRAIN_FAILED")
    assert campaign._ledger(tmp_path)["R|m|256|1"]["status"] == "SET_ASIDE"
