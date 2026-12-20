"""TEST-VDATA-004-001: ModelPackage v2 training-run binding and the promotion gate.

A v2 package is built in a temporary copy of the repository from the committed
``vision-sv-defect-detector@1.0.0`` record plus a synthetic training record, so the
gate is exercised without model files or a tracking server.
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
    main,
    pointer,
    promoted,
)
from vision_service.provenance import LOCK, lock_entries

REPO = Path(__file__).resolve().parents[3]
SOURCE = "services/vision-service/model-packages/vision-sv-defect-detector/1.0.0/package.json"
RUN = "0123456789abcdef0123456789abcdef"
CRITERION = {"metric": "/metrics/class_agnostic/ap50", "op": ">=", "value": 0.5}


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
        version="1.1.0",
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
    _write(
        root
        / "services/vision-service/model-packages/vision-sv-defect-detector/1.1.0/package.json",
        record,
    )
    _lock(root)
    return root


def _entry(repo: Path, **change: Any) -> dict[str, Any]:
    package = json.loads(
        (
            repo
            / "services/vision-service/model-packages/vision-sv-defect-detector/1.1.0/package.json"
        ).read_text()
    )
    entry = {
        "package": "vision-sv-defect-detector@1.1.0",
        "promoted_at": "2026-12-20T12:00:00Z",
        "promoted_by": "Selman Özdemir",
        "criteria": [CRITERION],
        "evaluation_sha256": package["evaluation"]["sha256"],
        "mlflow": {
            "registered_model": "vision-sv-defect-detector",
            "registered_version": 1,
            "run_id": RUN,
        },
        "supersedes": None,
    }
    entry.update(change)
    return entry


def _register(repo: Path, *entries: dict[str, Any]) -> None:
    _write(
        repo / REGISTER,
        {"schema": "vision.model-promotion-register/v1", "promotions": list(entries)},
    )


def test_v2_package_loads_and_binds_its_training_run(repo: Path) -> None:
    path = (
        repo
        / "services/vision-service/model-packages/vision-sv-defect-detector/1.1.0/package.json"
    )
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
    assert p.package == "vision-sv-defect-detector@1.1.0"
    assert promoted(repo)["vision-sv-defect-detector"].registered_version == 1


def test_no_register_means_nothing_promoted(repo: Path) -> None:
    assert check_register(repo) == []


def test_committed_register_passes_the_gate() -> None:
    current = promoted(REPO)["vision-sv-defect-detector"]
    assert current.package == "vision-sv-defect-detector@1.1.0"
    assert current.registered_model == "vision-sv-defect-detector"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"package": "vision-sv-defect-detector@1.0.0"}, "v2 ModelPackage"),
        ({"package": "vision-sv-defect-detector@9.9.9"}, "v2 ModelPackage"),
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
    path = (
        repo
        / "services/vision-service/model-packages/vision-sv-defect-detector/1.1.0/package.json"
    )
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
