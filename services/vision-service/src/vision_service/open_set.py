"""Open-set decision rule and ThresholdPolicyVersion records (WP-VIS-004; FR-VIS-006).

02 Open-Set / UNKNOWN behavior: a defect candidate is never forced into a known
class. With a known-class confidence and an anomaly/OOD score:

| known-class confidence | anomaly score | decision |
|---|---|---|
| high | low  | KNOWN_CLASS |
| high | high | KNOWN_CLASS_REVIEW_REQUIRED (known-class fit questioned) |
| low  | high | UNKNOWN_REVIEW_REQUIRED (open-set novel sample) |
| low  | low  | LOW_CONFIDENCE_REVIEW (selective-prediction review band) |

A candidate with no known-class prediction at all is UNKNOWN_REVIEW_REQUIRED: the
contract carries a class label for every non-UNKNOWN decision, and none exists.
Every decision except KNOWN_CLASS routes the candidate to human review.

A ThresholdPolicyVersion (``vision.threshold-policy/v1``) is versioned separately
from the models (02 Model/Threshold Separation): it names the ModelPackages whose
scores it thresholds, the two thresholds, the CALIBRATION partition they were
chosen on, and the pinned evaluation report that applied them unchanged to
FINAL_TEST. ``load_policy`` checks that chain.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from vision_service.model_packages import ModelPackageError, load_packages
from vision_service.splits import SplitGovernanceError, load_splits

KNOWN_CLASS = "KNOWN_CLASS"
KNOWN_CLASS_REVIEW_REQUIRED = "KNOWN_CLASS_REVIEW_REQUIRED"
UNKNOWN_REVIEW_REQUIRED = "UNKNOWN_REVIEW_REQUIRED"
LOW_CONFIDENCE_REVIEW = "LOW_CONFIDENCE_REVIEW"
DECISIONS = (
    KNOWN_CLASS,
    KNOWN_CLASS_REVIEW_REQUIRED,
    UNKNOWN_REVIEW_REQUIRED,
    LOW_CONFIDENCE_REVIEW,
)
POLICY_SCHEMA = "vision.threshold-policy/v1"
RULE = "02-open-set/v1"
POLICY_FIELDS = frozenset(
    {
        "schema",
        "policy_id",
        "version",
        "rule",
        "known_class_model",
        "ood_model",
        "thresholds",
        "calibration",
        "evaluation",
        "review_routing",
    }
)
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


class ThresholdPolicyError(ValueError):
    """A ThresholdPolicyVersion is malformed or not bound to its calibration."""


@dataclass(frozen=True)
class ThresholdPolicyVersion:
    policy_id: str
    version: str
    confidence_high: float
    anomaly_high: float

    @property
    def key(self) -> str:
        return f"{self.policy_id}@{self.version}"

    def decide(self, class_confidence: float | None, anomaly_score: float) -> str:
        return decide(
            class_confidence,
            anomaly_score,
            confidence_high=self.confidence_high,
            anomaly_high=self.anomaly_high,
        )


def decide(
    class_confidence: float | None,
    anomaly_score: float,
    *,
    confidence_high: float,
    anomaly_high: float,
) -> str:
    """The 02 open-set rule; ``class_confidence`` None means no known-class candidate."""
    anomalous = anomaly_score >= anomaly_high
    if class_confidence is None:
        return UNKNOWN_REVIEW_REQUIRED
    if class_confidence >= confidence_high:
        return KNOWN_CLASS_REVIEW_REQUIRED if anomalous else KNOWN_CLASS
    return UNKNOWN_REVIEW_REQUIRED if anomalous else LOW_CONFIDENCE_REVIEW


def review_required(decision: str) -> bool:
    if decision not in DECISIONS:
        raise ThresholdPolicyError(f"unknown open-set decision {decision!r}")
    return decision != KNOWN_CLASS


def candidate_fields(
    decision: str, class_label: str | None, class_confidence: float | None
) -> dict[str, Any]:
    """Contract fields of an InspectionObservation defect candidate for a decision."""
    if decision == UNKNOWN_REVIEW_REQUIRED:
        return {
            "open_set_decision": decision,
            "class_label": None,
            "class_confidence": None
            if class_confidence is None
            else round(class_confidence, 6),
        }
    if class_label is None or class_confidence is None:
        raise ThresholdPolicyError(
            f"{decision} needs a known-class label and confidence"
        )
    return {
        "open_set_decision": decision,
        "class_label": class_label,
        "class_confidence": round(class_confidence, 6),
    }


def _fail(message: str) -> ThresholdPolicyError:
    return ThresholdPolicyError(message)


def _obj(value: object, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(f"{what}: object required")
    return cast(dict[str, Any], value)


def _number(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _fail(f"{what}: number required")
    return float(value)


def load_policy(path: Path, repo: Path) -> ThresholdPolicyVersion:
    try:
        record = _obj(json.loads(path.read_text(encoding="utf-8")), "policy")
    except (OSError, ValueError):
        raise _fail("policy: unreadable JSON") from None
    if frozenset(record) != POLICY_FIELDS:
        raise _fail("policy: fields invalid")
    if record["schema"] != POLICY_SCHEMA or record["rule"] != RULE:
        raise _fail("policy: schema or rule invalid")
    version = str(record["version"])
    if not _VERSION.match(version):
        raise _fail("version: semantic version required")
    if path.stem != version or path.parent.name != record["policy_id"]:
        raise _fail("policy: file location differs from identity")
    try:
        packages = load_packages(repo)
        splits = load_splits(repo / "services/vision-service/datasets")
    except (ModelPackageError, SplitGovernanceError) as exc:
        raise _fail(f"catalog: {exc}") from None
    known = packages.get(str(record["known_class_model"]))
    ood = packages.get(str(record["ood_model"]))
    if known is None or ood is None:
        raise _fail("models: ModelPackages must be committed and valid")
    if (
        known["task"] not in {"classification", "localization"}
        or ood["task"] != "ood_detection"
    ):
        raise _fail("models: known-class model and ood_detection model required")
    thresholds = _obj(record["thresholds"], "thresholds")
    if set(thresholds) != {"known_class_confidence_high", "anomaly_score_high"}:
        raise _fail("thresholds: known_class_confidence_high and anomaly_score_high")
    confidence_high = _number(thresholds["known_class_confidence_high"], "thresholds")
    anomaly_high = _number(thresholds["anomaly_score_high"], "thresholds")
    if not 0 <= confidence_high <= 1 or anomaly_high < 0:
        raise _fail("thresholds: out of range")
    calibration = _obj(record["calibration"], "calibration")
    split = splits.get(str(calibration.get("split")))
    if (
        split is None
        or not split.sealed
        or calibration.get("partition") != "CALIBRATION"
    ):
        raise _fail(
            "calibration: thresholds must come from a sealed split's CALIBRATION"
        )
    ref = _obj(record["evaluation"], "evaluation")
    sha = str(ref.get("sha256", ""))
    try:
        data = (repo / str(ref.get("path", ""))).read_bytes()
    except OSError:
        raise _fail("evaluation: report missing") from None
    if not _SHA.match(sha) or hashlib.sha256(data).hexdigest() != sha:
        raise _fail("evaluation: report differs from its pinned sha256")
    report = _obj(json.loads(data), "evaluation")
    if report.get("final_test_digest") != split.final_test_digest:
        raise _fail("evaluation: report is not on the split's sealed FINAL_TEST")
    if report.get("model_onnx_sha256") != ood["artifact"]["sha256"]:
        raise _fail("evaluation: report is not for the ood_detection model")
    applied = _obj(report.get("thresholds"), "evaluation thresholds")
    if applied != {"anomaly_high": anomaly_high, "confidence_high": confidence_high}:
        raise _fail("evaluation: report applied different thresholds")
    routing = record["review_routing"]
    expected = {d: review_required(d) for d in DECISIONS}
    if routing != expected:
        raise _fail("review_routing: every decision except KNOWN_CLASS goes to review")
    return ThresholdPolicyVersion(
        str(record["policy_id"]), version, confidence_high, anomaly_high
    )


def load_policies(repo: Path) -> dict[str, ThresholdPolicyVersion]:
    root = repo / "services/vision-service/threshold-policies"
    result: dict[str, ThresholdPolicyVersion] = {}
    for path in sorted(root.glob("*/*.json")):
        policy = load_policy(path, repo)
        result[policy.key] = policy
    return result


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    repo = Path(args[0]) if args else Path(".")
    try:
        policies = load_policies(repo)
    except ThresholdPolicyError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}))
        return 1
    print(json.dumps({"status": "OK", "policies": sorted(policies)}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
