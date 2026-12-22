"""Vision ModelPackage lineage records (WP-VIS-002; FR-VIS-002, FR-VIS-003).

A ModelPackage record describes one exported ONNX model without containing it:
artifact identity (sha256, input contract), pre/postprocessing, operating threshold,
and the lineage chain DatasetVersion -> SplitManifest -> training recipe -> weights ->
ONNX artifact -> evaluation and parity reports (02: ModelPackage provenance chain).

``load_package`` checks that the chain is closed against the committed catalog:
- every training DatasetVersion is pinned and admissible as a core dependency;
- the SplitManifest is pinned, sealed, built on those versions, and its FINAL_TEST
  digest is the one the evaluation ran on;
- ``training_dataset_license_refs`` equals the licences of those versions;
- the evaluation and parity reports are committed, hash-pinned, name the same ONNX
  sha256, and parity passed;
- the package is not promoted (promotion is MLflow/WP-VDATA-004 governance).

WP-VIS-003 adds ``segmentation`` (FR-VIS-004) and ``anomaly_detection`` (FR-VIS-005).
An anomaly package must be a single ``anomaly`` score whose evaluation report states
how it is independent of the closed-set classifier (``independence``).
WP-VIS-004 adds ``ood_detection`` (FR-VIS-006): a single ``unknown`` score whose
evaluation report measured FINAL_TEST unknown elements held out of training.

WP-VDATA-004 adds schema v2: v1 plus ``training_run``, the MLflow run of the
training and the committed training record that names it (pinned by sha256 and
bound to the package's best weights). Only v2 packages can be promoted
(``vision_service.promotion``); ``promoted`` stays false in every record.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from vision_service.datasets import (
    DatasetGovernanceError,
    core_dependency_admissible,
    load_catalog,
)
from vision_service.splits import SplitGovernanceError, load_splits

PACKAGE_SCHEMA = "vision.model-package/v1"
PACKAGE_SCHEMA_V2 = "vision.model-package/v2"
SCHEMAS = frozenset({PACKAGE_SCHEMA, PACKAGE_SCHEMA_V2})
PACKAGE_FIELDS = frozenset(
    {
        "schema",
        "package_id",
        "version",
        "task",
        "model_family",
        "classes",
        "artifact",
        "preprocessing",
        "postprocessing",
        "operating_threshold",
        "lineage",
        "licences",
        "evaluation",
        "parity",
        "promoted",
    }
)
PACKAGE_FIELDS_V2 = PACKAGE_FIELDS | {"training_run"}
TASKS = frozenset(
    {
        "classification",
        "localization",
        "segmentation",
        "anomaly_detection",
        "ood_detection",
    }
)
_SHA = re.compile(r"^[0-9a-f]{64}$")
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")


class ModelPackageError(ValueError):
    """A ModelPackage record is malformed or its lineage chain is not closed."""


def _fail(message: str) -> ModelPackageError:
    return ModelPackageError(message)


def _obj(value: object, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(f"{what}: object required")
    return cast(dict[str, Any], value)


def _sha(value: object, what: str) -> str:
    if not isinstance(value, str) or not _SHA.match(value):
        raise _fail(f"{what}: sha256 required")
    return value


def _report(repo: Path, ref: dict[str, Any], what: str) -> dict[str, Any]:
    path = repo / str(ref.get("path", ""))
    try:
        data = path.read_bytes()
    except OSError:
        raise _fail(f"{what}: report missing") from None
    if hashlib.sha256(data).hexdigest() != _sha(ref.get("sha256"), what):
        raise _fail(f"{what}: report differs from its pinned sha256")
    return _obj(json.loads(data), what)


def load_package(path: Path, repo: Path) -> dict[str, Any]:
    datasets_root = repo / "services/vision-service/datasets"
    try:
        record = _obj(json.loads(path.read_text(encoding="utf-8")), "package")
    except (OSError, ValueError):
        raise _fail("package: unreadable JSON") from None
    expected = {PACKAGE_SCHEMA: PACKAGE_FIELDS, PACKAGE_SCHEMA_V2: PACKAGE_FIELDS_V2}
    if frozenset(record) != expected.get(str(record.get("schema"))):
        raise _fail("package: schema or fields invalid")
    if not _VERSION.match(str(record["version"])):
        raise _fail("version: semantic version required")
    if (
        path.parent.name != record["version"]
        or path.parent.parent.name != record["package_id"]
    ):
        raise _fail("package: file location differs from identity")
    if record["task"] not in TASKS:
        raise _fail("task: unknown task")
    if record["promoted"] is not False:
        raise _fail("promoted: promotion is not recorded here (WP-VDATA-004)")
    artifact = _obj(record["artifact"], "artifact")
    onnx_sha = _sha(artifact.get("sha256"), "artifact")
    if artifact.get("format") != "onnx":
        raise _fail("artifact: onnx format required")

    lineage = _obj(record["lineage"], "lineage")
    try:
        register, versions = load_catalog(datasets_root)
        splits = load_splits(datasets_root)
    except (DatasetGovernanceError, SplitGovernanceError) as exc:
        raise _fail(f"catalog: {exc}") from None
    keys = lineage.get("dataset_versions")
    if not isinstance(keys, list) or not keys:
        raise _fail("lineage: dataset_versions required")
    licences: set[str] = set()
    for key in cast(list[object], keys):
        item = versions.get(str(key))
        if item is None:
            raise _fail("lineage: dataset version not pinned in the catalog")
        if not core_dependency_admissible(item, register):
            raise _fail("lineage: dataset version is not core-admissible")
        licences.update(item.licence)
    split = splits.get(str(lineage.get("split_manifest")))
    if split is None or not split.sealed:
        raise _fail("lineage: split manifest must be pinned and sealed")
    if split.dataset_version not in cast(list[str], keys):
        raise _fail("lineage: split manifest is not over the training dataset")
    if lineage.get("final_test_digest") != split.final_test_digest:
        raise _fail("lineage: final_test_digest differs from the sealed manifest")

    licence_block = _obj(record["licences"], "licences")
    refs = licence_block.get("training_dataset_license_refs")
    if not isinstance(refs, list) or set(cast(list[str], refs)) != licences:
        raise _fail("licences: training_dataset_license_refs differ from the datasets")

    evaluation = _report(repo, _obj(record["evaluation"], "evaluation"), "evaluation")
    if evaluation.get("model_onnx_sha256") != onnx_sha:
        raise _fail("evaluation: report is not for this artifact")
    if evaluation.get("final_test_digest") != split.final_test_digest:
        raise _fail("evaluation: report is not on the sealed FINAL_TEST")
    if record["task"] == "anomaly_detection" and (
        record["classes"] != ["anomaly"] or not evaluation.get("independence")
    ):
        raise _fail("anomaly: one anomaly score with a stated classifier independence")
    if record["task"] == "ood_detection" and (
        record["classes"] != ["unknown"] or not _held_out_unknowns(evaluation)
    ):
        raise _fail("ood: one unknown score evaluated on held-out unknown classes")
    parity = _report(repo, _obj(record["parity"], "parity"), "parity")
    if parity.get("onnx_sha256") != onnx_sha or parity.get("verdict") != "PASS":
        raise _fail("parity: report must pass for this artifact")
    if record["schema"] == PACKAGE_SCHEMA_V2:
        run = _obj(record["training_run"], "training_run")
        if set(run) != {"system", "experiment", "run_id", "record"} or not (
            run["system"] == "mlflow"
            and re.match(r"^[0-9a-f]{32}$", str(run["run_id"]))
        ):
            raise _fail("training_run: system mlflow, experiment, run_id, record")
        training = _report(repo, _obj(run["record"], "training_run.record"), "training")
        tracking = training.get("tracking")
        if (
            not isinstance(tracking, dict)
            or cast(dict[str, Any], tracking).get("run_id") != run["run_id"]
            or training.get("best_weights_sha256") != lineage.get("best_weights_sha256")
        ):
            raise _fail("training_run: record must name this run and these weights")
    return record


def _held_out_unknowns(evaluation: dict[str, Any]) -> bool:
    elements = evaluation.get("elements")
    if not isinstance(elements, dict):
        return False
    final = cast(dict[str, Any], elements).get("final")
    if not isinstance(final, dict):
        return False
    count = cast(dict[str, Any], final).get("unknown")
    return isinstance(count, int) and not isinstance(count, bool) and count > 0


def load_packages(repo: Path) -> dict[str, dict[str, Any]]:
    root = repo / "services/vision-service/model-packages"
    result: dict[str, dict[str, Any]] = {}
    for path in sorted(root.glob("*/*/package.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and cast(dict[str, Any], raw).get("schema") in SCHEMAS:
            record = load_package(path, repo)
            result[f"{record['package_id']}@{record['version']}"] = record
    return result


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    repo = Path(args[0]) if args else Path(".")
    try:
        packages = load_packages(repo)
    except ModelPackageError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}))
        return 1
    print(json.dumps({"status": "OK", "packages": sorted(packages)}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
