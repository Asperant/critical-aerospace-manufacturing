"""ModelPackage promotion gate: candidate -> promoted (WP-VDATA-004; FR-VIS-015).

A ModelPackage record is immutable (``LOCK.json``) and always says
``promoted: false``. Promotion is recorded separately, in the append-only register
``model-packages/PROMOTIONS.json`` (``vision.model-promotion-register/v1``), so
promoting never edits a package. MLflow is tracking support only (02): the register
names the MLflow registered-model version that mirrors the promotion, but the gate
below — not MLflow — decides.

``check_register`` fails closed unless every entry:
- names a committed package that passes ``load_package`` (closed lineage, pinned
  evaluation and PASSing parity) and has schema v2 with an MLflow training run whose
  committed training record matches the package's weights;
- is locked in ``LOCK.json`` (the promoted bytes cannot change afterwards);
- pins the same evaluation report sha256 as the package;
- names a *selection* report (``selection``: path, sha256, partition) measured on
  CALIBRATION or DEV for the same ONNX and split, and states at least one acceptance
  criterion that holds on that selection report (JSON pointer, comparison,
  threshold). FINAL_TEST may measure a decision but never make it (01; 07 §9.1), so
  the package's FINAL_TEST evaluation is pinned as a measurement only and criteria
  are never checked against it;
- is not a second promotion of the same package; a ``supersedes`` entry must name an
  earlier promoted version of the same package id;
- names an MLflow registration bound to the package's training run.

The one promotion recorded before this rule (``PRE_PROTOCOL_INTERIM``) has no
selection report; it was decided on FINAL_TEST numbers and stays valid only as an
interim, serving-only promotion (``Promotion.interim``) until a selection-based
promotion supersedes it.

Entries are only appended: ``check_register`` also refuses a register that is not a
prefix-extension of the baseline register given with ``--base`` (CI passes the merge
base), so a promotion cannot be withdrawn or rewritten silently.
"""

from __future__ import annotations

import json
import operator
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from vision_service.model_packages import (
    ModelPackageError,
    _report,  # pyright: ignore[reportPrivateUsage]
    load_packages,
)
from vision_service.provenance import ProvenanceError, check_lock

REGISTER = "services/vision-service/model-packages/PROMOTIONS.json"
REGISTER_SCHEMA = "vision.model-promotion-register/v1"
ENTRY_FIELDS = frozenset(
    {
        "package",
        "promoted_at",
        "promoted_by",
        "criteria",
        "evaluation_sha256",
        "mlflow",
        "supersedes",
    }
)
SELECTION_PARTITIONS = frozenset({"CALIBRATION", "DEV"})
# Promoted before the selection rule; criteria were fixed after its FINAL_TEST
# numbers were known (evidence/WP-VDATA-004/README.md). Never extend this set.
PRE_PROTOCOL_INTERIM = frozenset({"vision-sv-defect-detector@1.1.0"})
OPS: dict[str, Callable[[float, float], bool]] = {
    ">=": operator.ge,
    "<=": operator.le,
}
_INSTANT = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
_ACTOR = re.compile(r"^[A-Za-zÀ-ž][A-Za-zÀ-ž .'-]{1,63}$")
_RUN = re.compile(r"^[0-9a-f]{32}$")


class PromotionError(ValueError):
    """The promotion register or one of its entries fails the gate."""


@dataclass(frozen=True)
class Promotion:
    package: str
    promoted_at: str
    registered_model: str
    registered_version: int
    interim: bool = False


def _fail(message: str) -> PromotionError:
    return PromotionError(message)


def _obj(value: object, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(f"{what}: object required")
    return cast(dict[str, Any], value)


def pointer(document: object, path: str) -> object:
    """RFC 6901 JSON pointer lookup; raises PromotionError when absent."""
    if not path.startswith("/"):
        raise _fail("criteria: metric must be a JSON pointer")
    value = document
    for raw in path[1:].split("/"):
        key = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict) and key in value:
            value = cast(dict[str, Any], value)[key]
        elif isinstance(value, list) and key.isdigit():
            items = cast(list[Any], value)
            if int(key) >= len(items):
                raise _fail(f"criteria: {path} absent from the evaluation report")
            value = items[int(key)]
        else:
            raise _fail(f"criteria: {path} absent from the evaluation report")
    return value


def _criteria(entry: dict[str, Any], evaluation: dict[str, Any]) -> None:
    items = entry["criteria"]
    if not isinstance(items, list) or not items:
        raise _fail("criteria: at least one acceptance criterion required")
    for raw in cast(list[object], items):
        item = _obj(raw, "criteria[]")
        if set(item) != {"metric", "op", "value"} or item["op"] not in OPS:
            raise _fail("criteria: {metric, op (>=|<=), value} required")
        threshold = item["value"]
        actual = pointer(evaluation, str(item["metric"]))
        if (
            isinstance(threshold, bool)
            or not isinstance(threshold, int | float)
            or isinstance(actual, bool)
            or not isinstance(actual, int | float)
        ):
            raise _fail(f"criteria: {item['metric']} is not numeric")
        if not OPS[str(item["op"])](float(actual), float(threshold)):
            raise _fail(f"criteria: {item['metric']} {item['op']} {threshold} not met")


def _selection(
    entry: dict[str, Any], record: dict[str, Any], repo: Path, key: str
) -> dict[str, Any]:
    ref = _obj(entry["selection"], "selection")
    if set(ref) != {"path", "sha256", "partition"}:
        raise _fail(f"{key}: selection {{path, sha256, partition}} required")
    if ref["partition"] not in SELECTION_PARTITIONS:
        raise _fail(f"{key}: selection must be measured on CALIBRATION or DEV")
    try:
        report = _report(repo, ref, "selection")
    except ModelPackageError as exc:
        raise _fail(f"{key}: {exc}") from None
    artifact = _obj(record["artifact"], "artifact")
    lineage = _obj(record["lineage"], "lineage")
    if (
        report.get("partition") != ref["partition"]
        or report.get("model_onnx_sha256") != artifact.get("sha256")
        or report.get("split") != lineage.get("split_manifest")
    ):
        raise _fail(
            f"{key}: selection report must measure this ONNX on the stated partition"
            " of the package split"
        )
    return report


def _training_run(record: dict[str, Any], repo: Path) -> str:
    run = _obj(record.get("training_run"), "training_run")
    if run.get("system") != "mlflow" or not _RUN.match(str(run.get("run_id", ""))):
        raise _fail("training_run: an MLflow run id is required for promotion")
    training = _report(
        repo, _obj(run.get("record"), "training_run.record"), "training record"
    )
    tracking = _obj(training.get("tracking"), "training record tracking")
    if tracking.get("run_id") != run["run_id"]:
        raise _fail("training_run: training record names another MLflow run")
    lineage = _obj(record["lineage"], "lineage")
    if training.get("best_weights_sha256") != lineage.get("best_weights_sha256"):
        raise _fail("training_run: training record is for other weights")
    return str(run["run_id"])


def load_register(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        document = _obj(json.loads(path.read_text(encoding="utf-8")), "register")
    except ValueError:
        raise _fail("register: unreadable JSON") from None
    if (
        set(document) != {"schema", "promotions"}
        or document["schema"] != REGISTER_SCHEMA
    ):
        raise _fail("register: schema invalid")
    entries = document["promotions"]
    if not isinstance(entries, list):
        raise _fail("register: promotions list required")
    return [_obj(e, "promotion") for e in cast(list[object], entries)]


def check_register(
    repo: Path, base: list[dict[str, Any]] | None = None
) -> list[Promotion]:
    entries = load_register(repo / REGISTER)
    if base is not None and entries[: len(base)] != base:
        raise _fail("register: entries may only be appended")
    try:
        packages = load_packages(repo)
        locked = check_lock(repo)
    except (ModelPackageError, ProvenanceError) as exc:
        raise _fail(f"catalog: {exc}") from None
    seen: dict[str, str] = {}
    out: list[Promotion] = []
    for entry in entries:
        key = str(entry.get("package"))
        interim = key in PRE_PROTOCOL_INTERIM and "selection" not in entry
        if frozenset(entry) != (
            ENTRY_FIELDS if interim else ENTRY_FIELDS | {"selection"}
        ):
            raise _fail("promotion: fields invalid (selection report required)")
        record = packages.get(key)
        if record is None or record.get("schema") != "vision.model-package/v2":
            raise _fail(f"{key}: a committed v2 ModelPackage is required")
        if key not in locked:
            raise _fail(f"{key}: package must be locked before promotion")
        if key in seen:
            raise _fail(f"{key}: already promoted")
        if not _INSTANT.match(str(entry["promoted_at"])) or not _ACTOR.match(
            str(entry["promoted_by"])
        ):
            raise _fail(f"{key}: promoted_at (UTC) and promoted_by required")
        ev_ref = _obj(record["evaluation"], "evaluation")
        if entry["evaluation_sha256"] != ev_ref.get("sha256"):
            raise _fail(f"{key}: evaluation_sha256 differs from the package")
        evaluation = _report(repo, ev_ref, "evaluation")
        _criteria(
            entry, evaluation if interim else _selection(entry, record, repo, key)
        )
        run_id = _training_run(record, repo)
        mlflow = _obj(entry["mlflow"], "mlflow")
        version = mlflow.get("registered_version")
        if (
            set(mlflow) != {"registered_model", "registered_version", "run_id"}
            or mlflow.get("registered_model") != record["package_id"]
            or isinstance(version, bool)
            or not isinstance(version, int)
            or version < 1
            or mlflow.get("run_id") != run_id
        ):
            raise _fail(
                f"{key}: MLflow registration must mirror the package and its run"
            )
        previous = entry["supersedes"]
        if previous is not None and (
            previous not in seen or str(previous).split("@")[0] != record["package_id"]
        ):
            raise _fail(
                f"{key}: supersedes must name an earlier promotion of the package"
            )
        seen[key] = str(entry["promoted_at"])
        out.append(
            Promotion(
                key,
                str(entry["promoted_at"]),
                str(mlflow["registered_model"]),
                version,
                interim,
            )
        )
    return out


def promoted(repo: Path) -> dict[str, Promotion]:
    """Currently promoted version per package id (latest entry wins)."""
    current: dict[str, Promotion] = {}
    for p in check_register(repo):
        current[p.package.split("@")[0]] = p
    return current


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    base: list[dict[str, Any]] | None = None
    if "--base" in args:
        i = args.index("--base")
        base_path = Path(args[i + 1])
        del args[i : i + 2]
        base = load_register(base_path) if base_path.exists() else []
    repo = Path(args[0]) if args else Path(".")
    try:
        entries = check_register(repo, base)
    except PromotionError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}))
        return 1
    print(
        json.dumps(
            {
                "status": "OK",
                "promoted": [e.package for e in entries],
                "interim": [e.package for e in entries if e.interim],
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
