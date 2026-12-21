"""TEST-VDATA-004-001: ModelPackage v2 training-run binding and the promotion gate.

A v2 package (version 1.2.0) is built in a temporary copy of the repository from the
committed ``vision-sv-defect-detector@1.0.0`` record plus a synthetic training record
and a synthetic CALIBRATION selection report, so the gate is exercised without model
files or a tracking server. The committed ``@1.1.0`` promotion is the one
pre-protocol interim entry (decided on FINAL_TEST numbers) and is tested as such.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from vision_service.model_packages import ModelPackageError, load_package
from vision_service.promotion import (
    REGISTER,
    PromotionError,
    check_register,
    load_register,
    main,
    pointer,
    promoted,
)
from vision_service.provenance import LOCK, lock_entries

REPO = Path(__file__).resolve().parents[3]
SOURCE = "services/vision-service/model-packages/vision-sv-defect-detector/1.0.0/package.json"
RUN = "0123456789abcdef0123456789abcdef"
CRITERION = {"metric": "/metrics/class_agnostic/ap50", "op": ">=", "value": 0.5}
VERSION = "1.2.0"
KEY = f"vision-sv-defect-detector@{VERSION}"
PKG = f"services/vision-service/model-packages/vision-sv-defect-detector/{VERSION}/package.json"
SELECTION = "evidence/WP-VDATA-004/eval/sv-detect-selection-test.json"
INTERIM = "vision-sv-defect-detector@1.1.0"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1) + "\n")


def _lock(repo: Path) -> None:
    _write(
        repo / LOCK,
        {"schema": "vision.model-package-lock/v1", "packages": lock_entries(repo)},
    )


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for rel in (
        "services/vision-service/datasets",
        "services/vision-service/model-packages",
        "evidence/WP-VIS-002",
        "evidence/WP-VIS-003",
        "evidence/WP-VIS-004",
        "evidence/WP-VDATA-004",
    ):
        shutil.copytree(REPO / rel, root / rel)
    # Each test writes its own register; the committed one is checked separately.
    (root / REGISTER).unlink(missing_ok=True)
    record = json.loads((REPO / SOURCE).read_text())
    training = {
        "schema": "vision.training-record/v1",
        "best_weights_sha256": record["lineage"]["best_weights_sha256"],
        "tracking": {
            "system": "mlflow",
            "experiment": "vision/sv-detect",
            "run_id": RUN,
        },
    }
    training_path = root / "evidence/WP-VDATA-004/training/sv-detect-test.json"
    _write(training_path, training)
    record.update(
        schema="vision.model-package/v2",
        version=VERSION,
        training_run={
            "system": "mlflow",
            "experiment": "vision/sv-detect",
            "run_id": RUN,
            "record": {
                "path": str(training_path.relative_to(root)),
                "sha256": _sha(training_path),
            },
        },
    )
    _write(root / PKG, record)
    _write(
        root / SELECTION,
        {
            "schema": "vision.model-evaluation/v1",
            "task": "sv-detect",
            "partition": "CALIBRATION",
            "model_onnx_sha256": record["artifact"]["sha256"],
            "split": record["lineage"]["split_manifest"],
            "metrics": {"class_agnostic": {"ap50": 0.9}, "calibration_only": 0.7},
        },
    )
    _lock(root)
    return root


def _selection(repo: Path, partition: str = "CALIBRATION") -> dict[str, Any]:
    return {
        "path": SELECTION,
        "sha256": _sha(repo / SELECTION),
        "partition": partition,
    }


def _entry(repo: Path, **change: Any) -> dict[str, Any]:
    package = json.loads((repo / PKG).read_text())
    entry = {
        "package": KEY,
        "promoted_at": "2026-12-20T12:00:00Z",
        "promoted_by": "Selman Özdemir",
        "criteria": [CRITERION],
        "evaluation_sha256": package["evaluation"]["sha256"],
        "mlflow": {
            "registered_model": "vision-sv-defect-detector",
            "registered_version": 2,
            "run_id": RUN,
        },
        "supersedes": None,
        "selection": _selection(repo),
    }
    entry.update(change)
    return entry


def _register(repo: Path, *entries: dict[str, Any]) -> None:
    _write(
        repo / REGISTER,
        {"schema": "vision.model-promotion-register/v1", "promotions": list(entries)},
    )


def test_v2_package_loads_and_binds_its_training_run(repo: Path) -> None:
    path = repo / PKG
    record = load_package(path, repo)
    assert record["training_run"]["run_id"] == RUN
    bad = copy.deepcopy(record)
    bad["training_run"]["run_id"] = "f" * 32
    _write(path, bad)
    with pytest.raises(ModelPackageError, match="training_run"):
        load_package(path, repo)


def test_committed_register_passes() -> None:
    assert main([str(REPO)]) == 0


def test_promotion_passes_the_gate(repo: Path) -> None:
    _register(repo, _entry(repo))
    (p,) = check_register(repo)
    assert p.package == KEY
    assert not p.interim
    assert promoted(repo)["vision-sv-defect-detector"].registered_version == 2


def test_no_register_means_nothing_promoted(repo: Path) -> None:
    assert check_register(repo) == []


def test_committed_register_passes_the_gate() -> None:
    current = promoted(REPO)["vision-sv-defect-detector"]
    assert current.package == INTERIM
    assert current.registered_model == "vision-sv-defect-detector"
    assert current.interim


def test_criteria_are_checked_on_the_selection_report_not_final_test(
    repo: Path,
) -> None:
    only_in_selection = {
        "metric": "/metrics/calibration_only",
        "op": ">=",
        "value": 0.5,
    }
    _register(repo, _entry(repo, criteria=[only_in_selection]))
    assert len(check_register(repo)) == 1
    # A metric present only in the FINAL_TEST evaluation report is not visible.
    final_only = {"metric": "/metrics/image_level/auroc", "op": ">=", "value": 0.5}
    _register(repo, _entry(repo, criteria=[final_only]))
    with pytest.raises(PromotionError, match="absent"):
        check_register(repo)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda r, d: d.update(partition="FINAL_TEST"), "CALIBRATION or DEV"),
        (lambda r, d: d.update(sha256="0" * 64), "sha256"),
        (lambda r, d: d.pop("partition"), "selection"),
        (lambda r, d: d.update(partition="DEV"), "stated partition"),
    ],
)
def test_selection_report_fails_closed(
    repo: Path, mutate: Callable[[Path, dict[str, Any]], None], message: str
) -> None:
    ref = _selection(repo)
    mutate(repo, ref)
    _register(repo, _entry(repo, selection=ref))
    with pytest.raises(PromotionError, match=message):
        check_register(repo)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("model_onnx_sha256", "f" * 64),
        ("split", "another-split@1"),
        ("partition", "FINAL_TEST"),
    ],
)
def test_selection_report_must_measure_this_onnx_on_its_split(
    repo: Path, field: str, value: str
) -> None:
    report = json.loads((repo / SELECTION).read_text())
    report[field] = value
    _write(repo / SELECTION, report)
    _register(repo, _entry(repo))
    with pytest.raises(PromotionError, match="selection report must measure"):
        check_register(repo)


def test_new_promotion_without_selection_is_rejected(repo: Path) -> None:
    entry = _entry(repo)
    del entry["selection"]
    _register(repo, entry)
    with pytest.raises(PromotionError, match="selection report required"):
        check_register(repo)


def test_interim_entry_is_flagged_and_superseded_by_a_selection_promotion(
    repo: Path,
) -> None:
    (interim,) = load_register(REPO / REGISTER)
    _register(repo, interim)
    (p,) = check_register(repo)
    assert p.package == INTERIM and p.interim
    _register(
        repo,
        interim,
        _entry(repo, supersedes=INTERIM, promoted_at="2026-12-21T00:00:00Z"),
    )
    current = promoted(repo)["vision-sv-defect-detector"]
    assert current.package == KEY and not current.interim


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"package": "vision-sv-defect-detector@1.0.0"}, "v2 ModelPackage"),
        ({"package": "vision-sv-defect-detector@9.9.9"}, "v2 ModelPackage"),
        ({"package": INTERIM}, "differs from the package"),
        ({"criteria": []}, "at least one"),
        ({"criteria": [{**CRITERION, "value": 0.999}]}, "not met"),
        ({"criteria": [{**CRITERION, "metric": "/no/such"}]}, "absent"),
        ({"criteria": [{**CRITERION, "op": "=="}]}, "op"),
        ({"criteria": [{**CRITERION, "metric": "/task"}]}, "not numeric"),
        ({"evaluation_sha256": "0" * 64}, "evaluation_sha256"),
        ({"promoted_at": "2026-12-20"}, "promoted_at"),
        ({"promoted_by": ""}, "promoted_by"),
        (
            {
                "mlflow": {
                    "registered_model": "other",
                    "registered_version": 1,
                    "run_id": RUN,
                }
            },
            "MLflow",
        ),
        (
            {
                "mlflow": {
                    "registered_model": "vision-sv-defect-detector",
                    "registered_version": 1,
                    "run_id": "a" * 32,
                }
            },
            "MLflow",
        ),
        (
            {
                "mlflow": {
                    "registered_model": "vision-sv-defect-detector",
                    "registered_version": 0,
                    "run_id": RUN,
                }
            },
            "MLflow",
        ),
        ({"supersedes": "vision-sv-defect-detector@1.0.0"}, "supersedes"),
    ],
)
def test_gate_fails_closed(repo: Path, change: dict[str, Any], message: str) -> None:
    _register(repo, _entry(repo, **change))
    with pytest.raises(PromotionError, match=message):
        check_register(repo)


def test_unknown_entry_field_is_rejected(repo: Path) -> None:
    _register(repo, {**_entry(repo), "note": "x"})
    with pytest.raises(PromotionError, match="fields"):
        check_register(repo)


def test_double_promotion_is_rejected(repo: Path) -> None:
    _register(repo, _entry(repo), _entry(repo))
    with pytest.raises(PromotionError, match="already promoted"):
        check_register(repo)


def test_unlocked_or_modified_package_cannot_be_promoted(repo: Path) -> None:
    _register(repo, _entry(repo))
    path = repo / PKG
    record = json.loads(path.read_text())
    record["model_family"] = "edited after lock"
    _write(path, record)
    with pytest.raises(PromotionError, match="modified"):
        check_register(repo)


def test_training_record_must_name_the_run(repo: Path) -> None:
    training = repo / "evidence/WP-VDATA-004/training/sv-detect-test.json"
    data = json.loads(training.read_text())
    data["tracking"]["run_id"] = "b" * 32
    _write(training, data)
    _register(repo, _entry(repo))
    with pytest.raises(PromotionError):
        check_register(repo)


def test_register_is_append_only(repo: Path) -> None:
    first = _entry(repo)
    _register(repo)
    assert check_register(repo, base=[]) == []
    _register(repo, first)
    assert len(check_register(repo, base=[])) == 1
    _register(repo)
    with pytest.raises(PromotionError, match="appended"):
        check_register(repo, base=[first])
    _register(repo, {**first, "promoted_by": "Someone Else"})
    with pytest.raises(PromotionError, match="appended"):
        check_register(repo, base=[first])


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(schema="vision.model-promotion-register/v0"),
        lambda d: d.update(promotions={}),
        lambda d: d.update(extra=1),
    ],
)
def test_register_shape(repo: Path, mutate: Callable[[dict[str, Any]], None]) -> None:
    doc: dict[str, Any] = {
        "schema": "vision.model-promotion-register/v1",
        "promotions": [],
    }
    mutate(doc)
    _write(repo / REGISTER, doc)
    with pytest.raises(PromotionError, match="register"):
        check_register(repo)


def test_pointer() -> None:
    doc = {"a": {"b/c": [1, {"d": 2.5}]}}
    assert pointer(doc, "/a/b~1c/1/d") == 2.5
    with pytest.raises(PromotionError):
        pointer(doc, "a")
