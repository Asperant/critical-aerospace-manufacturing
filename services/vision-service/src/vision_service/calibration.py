"""Confidence calibration records (WP-VIS-005; FR-VIS-008).

A ConfidenceCalibration (``vision.confidence-calibration/v1``) maps a model's raw
class confidence to a calibrated probability that the candidate is correct. It is
fitted on the CALIBRATION partition only and pinned to the evaluation report that
applied it unchanged to FINAL_TEST. Method ``platt-logit/v1``:
``p = sigmoid(a * logit(clip(s)) + b)``. The map is monotone, so ranking and AUROC
are unchanged; only the meaning of the number changes.

An observation may report ``confidence_calibration: CALIBRATED`` only for
confidences passed through a committed record (``load_calibrations``).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from vision_service.model_packages import ModelPackageError, load_packages
from vision_service.splits import SplitGovernanceError, load_splits

SCHEMA = "vision.confidence-calibration/v1"
METHOD = "platt-logit/v1"
FIELDS = frozenset(
    {
        "schema",
        "calibration_id",
        "version",
        "model",
        "method",
        "parameters",
        "applies_to",
        "calibration",
        "evaluation",
    }
)
EPS = 1e-6
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


class CalibrationError(ValueError):
    """A calibration record is malformed or not bound to its fit and evaluation."""


def _logit(score: float) -> float:
    s = min(max(score, EPS), 1 - EPS)
    return math.log(s / (1 - s))


def apply_platt(score: float, a: float, b: float) -> float:
    return apply_platt_logit(_logit(score), a, b)


def fit_platt(
    scores: Sequence[float], correct: Sequence[float], *, iterations: int = 100
) -> tuple[float, float]:
    """Maximum-likelihood (a, b) by Newton's method on the logistic log-loss."""
    if len(scores) != len(correct) or not scores:
        raise CalibrationError("fit needs matching, non-empty scores and labels")
    if len({bool(c) for c in correct}) < 2:
        raise CalibrationError("fit needs both correct and incorrect examples")
    xs = [_logit(s) for s in scores]
    a, b = 1.0, 0.0
    for _ in range(iterations):
        g_a = g_b = h_aa = h_ab = h_bb = 0.0
        for x, y in zip(xs, correct, strict=True):
            p = apply_platt_logit(x, a, b)
            w = max(p * (1 - p), 1e-12)
            g_a += (p - y) * x
            g_b += p - y
            h_aa += w * x * x
            h_ab += w * x
            h_bb += w
        det = h_aa * h_bb - h_ab * h_ab
        if det <= 0:
            break
        da = (h_bb * g_a - h_ab * g_b) / det
        db = (h_aa * g_b - h_ab * g_a) / det
        a, b = a - da, b - db
        if abs(da) < 1e-10 and abs(db) < 1e-10:
            break
    return a, b


def apply_platt_logit(x: float, a: float, b: float) -> float:
    z = a * x + b
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)


@dataclass(frozen=True)
class ConfidenceCalibration:
    calibration_id: str
    version: str
    model: str
    a: float
    b: float

    @property
    def key(self) -> str:
        return f"{self.calibration_id}@{self.version}"

    def calibrate(self, score: float) -> float:
        if not 0 <= score <= 1:
            raise CalibrationError("raw confidence must be within [0, 1]")
        return apply_platt(score, self.a, self.b)


def _obj(value: object, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CalibrationError(f"{what}: object required")
    return cast(dict[str, Any], value)


def _number(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise CalibrationError(f"{what}: number required")
    if not math.isfinite(float(value)):
        raise CalibrationError(f"{what}: finite number required")
    return float(value)


def load_calibration(path: Path, repo: Path) -> ConfidenceCalibration:
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise CalibrationError("calibration: unreadable JSON") from None
    record = _obj(raw, "calibration")
    if frozenset(record) != FIELDS:
        raise CalibrationError("calibration: fields invalid")
    if record["schema"] != SCHEMA or record["method"] != METHOD:
        raise CalibrationError("calibration: schema or method invalid")
    version = str(record["version"])
    if not _VERSION.match(version):
        raise CalibrationError("version: semantic version required")
    if path.stem != version or path.parent.name != record["calibration_id"]:
        raise CalibrationError("calibration: file location differs from identity")
    if record["applies_to"] != "class_confidence":
        raise CalibrationError("applies_to: class_confidence only")
    try:
        packages = load_packages(repo)
        splits = load_splits(repo / "services/vision-service/datasets")
    except (ModelPackageError, SplitGovernanceError) as exc:
        raise CalibrationError(f"catalog: {exc}") from None
    model = packages.get(str(record["model"]))
    if model is None or model["task"] not in {"classification", "localization"}:
        raise CalibrationError(
            "model: a committed known-class ModelPackage is required"
        )
    parameters = _obj(record["parameters"], "parameters")
    if set(parameters) != {"a", "b"}:
        raise CalibrationError("parameters: a and b required")
    a = _number(parameters["a"], "parameters")
    b = _number(parameters["b"], "parameters")
    if a <= 0:
        raise CalibrationError("parameters: a must be positive (monotone map)")
    calibration = _obj(record["calibration"], "calibration")
    split = splits.get(str(calibration.get("split")))
    if (
        split is None
        or not split.sealed
        or calibration.get("partition") != "CALIBRATION"
    ):
        raise CalibrationError("calibration: fit must use a sealed split's CALIBRATION")
    if model["lineage"].get("split_manifest") != split.key:
        raise CalibrationError(
            "calibration: split differs from the model's split manifest"
        )
    ref = _obj(record["evaluation"], "evaluation")
    sha = str(ref.get("sha256", ""))
    try:
        data = (repo / str(ref.get("path", ""))).read_bytes()
    except OSError:
        raise CalibrationError("evaluation: report missing") from None
    if not _SHA.match(sha) or hashlib.sha256(data).hexdigest() != sha:
        raise CalibrationError("evaluation: report differs from its pinned sha256")
    report = _obj(json.loads(data), "evaluation")
    if report.get("model_onnx_sha256") != model["artifact"]["sha256"]:
        raise CalibrationError("evaluation: report is not for this model artifact")
    if report.get("final_test_digest") != split.final_test_digest:
        raise CalibrationError(
            "evaluation: report is not on the split's sealed FINAL_TEST"
        )
    if report.get("fit_partition") != "CALIBRATION" or report.get("method") != METHOD:
        raise CalibrationError(
            "evaluation: report used another fit partition or method"
        )
    if report.get("parameters") != {"a": a, "b": b}:
        raise CalibrationError("evaluation: report applied different parameters")
    return ConfidenceCalibration(
        str(record["calibration_id"]), version, str(record["model"]), a, b
    )


def load_calibrations(repo: Path) -> dict[str, ConfidenceCalibration]:
    root = repo / "services/vision-service/calibrations"
    result: dict[str, ConfidenceCalibration] = {}
    for path in sorted(root.glob("*/*.json")):
        record = load_calibration(path, repo)
        result[record.key] = record
    return result


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    repo = Path(args[0]) if args else Path(".")
    try:
        records = load_calibrations(repo)
    except CalibrationError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}))
        return 1
    print(json.dumps({"status": "OK", "calibrations": sorted(records)}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
