"""Provenance, confidence and calibration in Vision outputs (WP-VIS-005; FR-VIS-007,
FR-VIS-008).

TEST-VIS-PROVENANCE (TEST-VIS-005-001):
- the runtime observation's pipeline identity equals the identity built from
  committed, locked package records;
- released ModelPackage records are immutable (lock), and each broken lock state is
  rejected;
- the committed ConfidenceCalibration is bound to its model, CALIBRATION partition
  and pinned FINAL_TEST report; calibrated confidences are valid contract values;
  each broken binding is rejected.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from cap_contracts import BoundaryValidator
from conftest import encode_png, gray
from test_pipeline import run, with_defect
from vision_service.baseline import MODEL_PACKAGE_ID, MODEL_VERSION, ThresholdPolicy
from vision_service.calibration import (
    CalibrationError,
    apply_platt,
    fit_platt,
    load_calibration,
    load_calibrations,
)
from vision_service.preprocessing import PREPROCESSING_VERSION
from vision_service.provenance import (
    LOCK,
    ProvenanceError,
    check_lock,
    model_entry,
    pipeline_identity,
)

REPO = Path(__file__).resolve().parents[3]
CALIBRATION = "services/vision-service/calibrations/vision-sv-detector-platt/1.0.0.json"


def test_runtime_identity_is_bound_to_committed_locked_records(
    clock: Any, observation_validator: BoundaryValidator
) -> None:
    observation = run(encode_png(gray(with_defect())), clock, observation_validator)
    expected = pipeline_identity(
        REPO,
        [f"{MODEL_PACKAGE_ID}@{MODEL_VERSION}"],
        preprocessing_version=PREPROCESSING_VERSION,
        threshold_policy_version=ThresholdPolicy().version,
    )
    assert observation["pipeline_identity"] == expected
    # Raw baseline scores are never reported as calibrated.
    assert observation["confidence_calibration"] == "UNCALIBRATED"


def test_model_entries_map_package_tasks_to_contract_tasks() -> None:
    assert (
        model_entry(REPO, "vision-sv-defect-detector@1.0.0")["task"] == "LOCALIZATION"
    )
    assert model_entry(REPO, "vision-ksdd2-anomaly-patchcore@1.0.0")["task"] == (
        "ANOMALY_DETECTION"
    )
    with pytest.raises(ProvenanceError, match="no InspectionObservation v1 task"):
        model_entry(REPO, "vision-sv-ood-knn@1.0.0")
    with pytest.raises(ProvenanceError, match="not a committed"):
        model_entry(REPO, "vision-unknown@9.9.9")


def test_preprocessing_mismatch_is_refused() -> None:
    with pytest.raises(ProvenanceError, match="preprocessing"):
        pipeline_identity(
            REPO,
            [f"{MODEL_PACKAGE_ID}@{MODEL_VERSION}"],
            preprocessing_version="vision-prep-other/9",
            threshold_policy_version="tp/1",
        )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for rel in (
        "services/vision-service/datasets",
        "services/vision-service/model-packages",
        "services/vision-service/calibrations",
        "evidence/WP-VIS-002",
        "evidence/WP-VIS-003",
        "evidence/WP-VIS-004",
        "evidence/WP-VDATA-004",
        "evidence/WP-VIS-005",
    ):
        shutil.copytree(REPO / rel, tmp_path / rel)
    return tmp_path


def test_lock_detects_a_modified_released_package(repo: Path) -> None:
    assert check_lock(repo)
    path = (
        repo
        / "services/vision-service/model-packages/vision-sv-defect-detector/1.0.0/package.json"
    )
    record = json.loads(path.read_text())
    record["operating_threshold"]["rule"] = "edited after release"
    path.write_text(json.dumps(record, indent=2) + "\n")
    with pytest.raises(ProvenanceError, match="was modified"):
        check_lock(repo)


def test_lock_detects_a_removed_released_package(repo: Path) -> None:
    shutil.rmtree(repo / "services/vision-service/model-packages/vision-sv-ood-knn")
    with pytest.raises(ProvenanceError, match="is missing"):
        check_lock(repo)


def test_lock_detects_an_unlocked_package(repo: Path) -> None:
    source = repo / "services/vision-service/model-packages/vision-sv-ood-knn/1.0.0"
    shutil.copytree(source, source.parent / "1.0.1")
    with pytest.raises(ProvenanceError, match="not locked"):
        check_lock(repo)


def test_lock_rejects_a_malformed_lock(repo: Path) -> None:
    (repo / LOCK).write_text(json.dumps({"schema": "other", "packages": {}}))
    with pytest.raises(ProvenanceError, match="schema"):
        check_lock(repo)


def test_platt_fit_recovers_parameters_and_is_monotone() -> None:
    scores = [i / 100 for i in range(1, 100)]
    correct = [1.0 if apply_platt(s, 2.0, -1.0) > 0.5 else 0.0 for s in scores]
    a, b = fit_platt(scores, correct)
    assert a > 0
    calibrated = [apply_platt(s, a, b) for s in scores]
    assert calibrated == sorted(calibrated)
    with pytest.raises(CalibrationError):
        fit_platt([0.2, 0.4], [1.0, 1.0])


def test_committed_calibration_is_bound_and_reproduces_its_report(
    clock: Any, observation_validator: BoundaryValidator
) -> None:
    records = load_calibrations(REPO)
    assert set(records) == {"vision-sv-detector-platt@1.0.0"}
    record = records["vision-sv-detector-platt@1.0.0"]
    report = json.loads(
        (REPO / "evidence/WP-VIS-005/eval/sv-calibration.json").read_text()
    )
    assert report["final_calibrated"]["ece"] < report["final_uncalibrated"]["ece"]
    # A calibrated confidence is a valid contract value on a CALIBRATED observation.
    observation = run(encode_png(gray(with_defect())), clock, observation_validator)
    defect = observation["defects"][0]
    defect.update(
        open_set_decision="KNOWN_CLASS",
        class_label="spot",
        class_confidence=round(record.calibrate(0.83), 6),
    )
    observation["confidence_calibration"] = "CALIBRATED"
    observation_validator.validate(observation, role="producer")
    with pytest.raises(CalibrationError):
        record.calibrate(1.5)


def edit(repo: Path, change: Callable[[dict[str, Any]], None]) -> Path:
    path = repo / CALIBRATION
    record = json.loads(path.read_text())
    change(record)
    path.write_text(json.dumps(record))
    return path


def _param(r: dict[str, Any]) -> None:
    r["parameters"]["a"] += 0.1


def _negative(r: dict[str, Any]) -> None:
    r["parameters"]["a"] = -1.0


def _sha(r: dict[str, Any]) -> None:
    r["evaluation"]["sha256"] = "0" * 64


@pytest.mark.parametrize(
    ("change", "match"),
    [
        (lambda r: r.update(version="1.0.1"), "file location"),
        (lambda r: r.update(method="isotonic"), "schema or method"),
        (lambda r: r.pop("applies_to"), "fields"),
        (lambda r: r.update(applies_to="anomaly_score"), "applies_to"),
        (lambda r: r.update(model="vision-sv-ood-knn@1.0.0"), "known-class"),
        (
            lambda r: r.update(model="vision-ksdd2-defect-detector@1.0.0"),
            "split differs",
        ),
        (lambda r: r["calibration"].update(partition="FINAL_TEST"), "CALIBRATION"),
        (_param, "different parameters"),
        (_negative, "monotone"),
        (_sha, "pinned sha256"),
        (lambda r: r.update(parameters=[]), "parameters: object"),
    ],
)
def test_broken_calibration_is_rejected(
    repo: Path, change: Callable[[dict[str, Any]], None], match: str
) -> None:
    path = edit(repo, change)
    with pytest.raises(CalibrationError, match=match):
        load_calibration(path, repo)
