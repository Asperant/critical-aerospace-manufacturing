"""Open-set decision rule and ThresholdPolicyVersion (WP-VIS-004; FR-VIS-006).

TEST-VIS-OOD (TEST-VIS-004-001): the 02 open-set table, review routing of every
non-KNOWN_CLASS decision, InspectionObservation v1 validity of each decision's
candidate fields, and the committed ThresholdPolicyVersion bound to its models,
CALIBRATION partition and pinned FINAL_TEST evaluation; each broken link rejected.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from cap_contracts import BoundaryValidator, ContractViolation
from conftest import encode_png, gray
from test_pipeline import run, with_defect
from vision_service.open_set import (
    DECISIONS,
    KNOWN_CLASS,
    KNOWN_CLASS_REVIEW_REQUIRED,
    LOW_CONFIDENCE_REVIEW,
    UNKNOWN_REVIEW_REQUIRED,
    ThresholdPolicyError,
    candidate_fields,
    decide,
    load_policies,
    load_policy,
    review_required,
)

REPO = Path(__file__).resolve().parents[3]
POLICY = "services/vision-service/threshold-policies/vision-sv-open-set/1.0.0.json"
T = {"confidence_high": 0.5, "anomaly_high": 1.0}


@pytest.mark.parametrize(
    ("confidence", "score", "expected"),
    [
        (0.9, 0.2, KNOWN_CLASS),
        (0.9, 1.5, KNOWN_CLASS_REVIEW_REQUIRED),
        (0.1, 1.5, UNKNOWN_REVIEW_REQUIRED),
        (0.1, 0.2, LOW_CONFIDENCE_REVIEW),
        (None, 0.2, UNKNOWN_REVIEW_REQUIRED),
        (0.5, 1.0, KNOWN_CLASS_REVIEW_REQUIRED),  # thresholds are inclusive
    ],
)
def test_open_set_table(confidence: float | None, score: float, expected: str) -> None:
    assert decide(confidence, score, **T) == expected


def test_only_known_class_skips_review() -> None:
    assert [d for d in DECISIONS if not review_required(d)] == [KNOWN_CLASS]
    with pytest.raises(ThresholdPolicyError):
        review_required("UNKNOWN")


def test_unknown_never_carries_a_forced_label() -> None:
    fields = candidate_fields(UNKNOWN_REVIEW_REQUIRED, "spot", 0.3)
    assert fields["class_label"] is None
    with pytest.raises(ThresholdPolicyError):
        candidate_fields(KNOWN_CLASS, None, None)


@pytest.mark.parametrize("decision", DECISIONS)
def test_candidate_fields_satisfy_the_observation_contract(
    decision: str, clock: Any, observation_validator: BoundaryValidator
) -> None:
    observation = run(encode_png(gray(with_defect())), clock, observation_validator)
    observation["defects"][0].update(candidate_fields(decision, "spot", 0.42))
    observation["review_required"] = any(
        review_required(d["open_set_decision"]) for d in observation["defects"]
    )
    observation_validator.validate(observation, role="producer")
    observation_validator.validate(observation, role="consumer")


def test_contract_rejects_a_label_on_unknown(
    clock: Any, observation_validator: BoundaryValidator
) -> None:
    observation = run(encode_png(gray(with_defect())), clock, observation_validator)
    observation["defects"][0].update(
        open_set_decision=UNKNOWN_REVIEW_REQUIRED,
        class_label="spot",
        class_confidence=0.9,
    )
    with pytest.raises(ContractViolation):
        observation_validator.validate(observation, role="producer")


def test_committed_policy_is_bound() -> None:
    policies = load_policies(REPO)
    assert set(policies) == {"vision-sv-open-set@1.0.0"}
    policy = policies["vision-sv-open-set@1.0.0"]
    report = json.loads((REPO / "evidence/WP-VIS-004/eval/sv-ood.json").read_text())
    # The FINAL_TEST decision table is reproduced by the committed policy.
    for row in report["rows"]:
        confidence = row["class_confidence"] if row["pred_class"] else None
        assert policy.decide(confidence, row["ood_score"]) == row["decision"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for rel in (
        "services/vision-service/datasets",
        "services/vision-service/model-packages",
        "services/vision-service/threshold-policies",
        "evidence/WP-VIS-002",
        "evidence/WP-VIS-003",
        "evidence/WP-VIS-004",
        "evidence/WP-VDATA-004",
    ):
        shutil.copytree(REPO / rel, tmp_path / rel)
    return tmp_path


def edit(repo: Path, change: Callable[[dict[str, Any]], None]) -> Path:
    path = repo / POLICY
    record = json.loads(path.read_text())
    change(record)
    path.write_text(json.dumps(record))
    return path


def test_copy_loads(repo: Path) -> None:
    assert load_policy(repo / POLICY, repo).key == "vision-sv-open-set@1.0.0"


def _threshold(r: dict[str, Any]) -> None:
    r["thresholds"]["anomaly_score_high"] += 0.01


def _routing(r: dict[str, Any]) -> None:
    r["review_routing"][LOW_CONFIDENCE_REVIEW] = False


def _sha(r: dict[str, Any]) -> None:
    r["evaluation"]["sha256"] = "0" * 64


@pytest.mark.parametrize(
    ("change", "match"),
    [
        (lambda r: r.update(version="1.0.1"), "file location"),
        (lambda r: r.update(rule="other"), "schema or rule"),
        (lambda r: r.pop("review_routing"), "fields"),
        (lambda r: r.update(ood_model="vision-sv-defect-detector@1.0.0"), "models"),
        (lambda r: r.update(known_class_model="vision-sv-ood-knn@1.0.0"), "models"),
        (lambda r: r.update(known_class_model="missing@1.0.0"), "models"),
        (lambda r: r["calibration"].update(partition="FINAL_TEST"), "calibration"),
        (lambda r: r["calibration"].update(split="missing@1"), "calibration"),
        (_threshold, "different thresholds"),
        (_routing, "review_routing"),
        (_sha, "pinned sha256"),
        (lambda r: r.update(thresholds=[]), "thresholds: object"),
    ],
)
def test_broken_policy_is_rejected(
    repo: Path, change: Callable[[dict[str, Any]], None], match: str
) -> None:
    path = edit(repo, change)
    with pytest.raises(ThresholdPolicyError, match=match):
        load_policy(path, repo)
