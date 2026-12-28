"""Pipeline provenance binding and ModelPackage immutability (WP-VIS-005; FR-VIS-007).

Every observation names its ModelVersions, PreprocessingVersion,
ThresholdPolicyVersion and output schema (02 VIS-E11 pipeline identity). This module
builds that identity only from committed, locked package records, so an
observation can never cite a model that is not in the repository or whose record
changed after release.

Immutability: ``model-packages/LOCK.json`` pins the sha256 of every committed
``package.json``. ``check_lock`` fails when a package file is missing from the lock,
when a locked file is missing, or when a file differs from its pinned digest. A
changed model is a new version directory with a new lock entry; an existing entry
is never rewritten.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

PACKAGES = Path("services/vision-service/model-packages")
LOCK = PACKAGES / "LOCK.json"
LOCK_SCHEMA = "vision.model-package-lock/v1"
OUTPUT_SCHEMA_VERSION = "vision.inspection-observation.v1"
# Package task -> InspectionObservation v1 pipeline_identity.models[].task.
CONTRACT_TASKS = {
    "classification": "CLASSIFICATION",
    "localization": "LOCALIZATION",
    "segmentation": "SEGMENTATION",
    "anomaly_detection": "ANOMALY_DETECTION",
}
BASELINE_SCHEMA = "vision.cpu-smoke-package/v1"


class ProvenanceError(ValueError):
    """A model reference is not a committed, locked, contract-expressible package."""


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _package_files(repo: Path) -> dict[str, Path]:
    root = repo / PACKAGES
    return {
        f"{p.parent.parent.name}@{p.parent.name}": p
        for p in sorted(root.glob("*/*/package.json"))
    }


def lock_entries(repo: Path) -> dict[str, str]:
    """Digest of every committed package.json, keyed ``package_id@version``."""
    return {key: _digest(path) for key, path in _package_files(repo).items()}


def check_lock(repo: Path) -> dict[str, str]:
    try:
        raw: object = json.loads((repo / LOCK).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ProvenanceError("lock: unreadable JSON") from None
    if not isinstance(raw, dict):
        raise ProvenanceError("lock: object required")
    record = cast(dict[str, Any], raw)
    if set(record) != {"schema", "packages"} or record["schema"] != LOCK_SCHEMA:
        raise ProvenanceError("lock: schema or fields invalid")
    raw_pinned = record["packages"]
    if not isinstance(raw_pinned, dict):
        raise ProvenanceError("lock: packages object required")
    pinned = {str(k): str(v) for k, v in cast(dict[object, object], raw_pinned).items()}
    actual = lock_entries(repo)
    for key in sorted(set(pinned) - set(actual)):
        raise ProvenanceError(f"lock: released package {key} is missing")
    for key in sorted(set(actual) - set(pinned)):
        raise ProvenanceError(f"lock: package {key} is not locked")
    for key, digest in sorted(actual.items()):
        if pinned[key] != digest:
            raise ProvenanceError(f"lock: released package {key} was modified")
    return pinned


def resolve(repo: Path, key: str) -> dict[str, Any]:
    """The committed, locked package record for ``package_id@version``."""
    check_lock(repo)
    path = _package_files(repo).get(key)
    if path is None:
        raise ProvenanceError(f"model: {key} is not a committed ModelPackage")
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


def model_entry(repo: Path, key: str) -> dict[str, str]:
    record = resolve(repo, key)
    if record.get("schema") == BASELINE_SCHEMA:
        task = "BASELINE_ALGORITHM"
    else:
        task = CONTRACT_TASKS.get(str(record.get("task")))
        if task is None:
            raise ProvenanceError(
                f"model: task {record.get('task')!r} has no InspectionObservation v1 task"
            )
    return {
        "task": task,
        "model_package_id": str(record["package_id"]),
        "model_version": str(record["version"]),
    }


def pipeline_identity(
    repo: Path,
    models: Sequence[str],
    *,
    preprocessing_version: str,
    threshold_policy_version: str,
) -> dict[str, Any]:
    """InspectionObservation v1 ``pipeline_identity`` from committed records only."""
    if not models:
        raise ProvenanceError("models: at least one model is required")
    entries = [model_entry(repo, key) for key in models]
    for key in models:
        expected = resolve(repo, key).get("preprocessing_version")
        if expected is not None and expected != preprocessing_version:
            raise ProvenanceError(f"preprocessing: {key} was packaged with {expected}")
    return {
        "models": entries,
        "preprocessing_version": preprocessing_version,
        "threshold_policy_version": threshold_policy_version,
        "output_schema_version": OUTPUT_SCHEMA_VERSION,
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    repo = Path(args[0]) if args else Path(".")
    try:
        pinned = check_lock(repo)
    except ProvenanceError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}))
        return 1
    print(json.dumps({"status": "OK", "locked_packages": sorted(pinned)}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
