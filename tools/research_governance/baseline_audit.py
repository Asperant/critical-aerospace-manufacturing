"""Read-only integrity audit for versioned DEV/CAL BaselineRun artifacts.

WP-RES-006 consumes baseline evidence from immutable run directories. This
module verifies schema, content digests, the BaselineRun-to-RunManifest binding,
and every referenced artifact without executing a baseline or rewriting evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError

from .governance import GovernanceError, content_sha256

SCHEMAS_DIR = Path(__file__).resolve().parent / "schemas"


class BaselineAuditError(GovernanceError):
    """A baseline artifact is malformed, unbound, or has changed on disk."""


def _pairs_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise BaselineAuditError("duplicate JSON object key")
        result[key] = value
    return result


def _read_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_pairs_without_duplicates,
        )
    except BaselineAuditError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise BaselineAuditError(f"{label}: unreadable JSON") from error
    if not isinstance(value, dict):
        raise BaselineAuditError(f"{label}: JSON object required")
    return value


def _validate(record: Mapping[str, Any], schema_name: str, label: str) -> None:
    schema = _read_object(SCHEMAS_DIR / schema_name, schema_name)
    try:
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(dict(record))
    except (SchemaError, ValidationError) as error:
        raise BaselineAuditError(f"{label}: schema validation failed") from error


def _verify_digest(record: Mapping[str, Any], field: str, label: str) -> None:
    value = record.get(field)
    if not isinstance(value, str) or content_sha256(record, field) != value:
        raise BaselineAuditError(f"{label}: {field} mismatch")


def _verify_artifact_ref(
    run_dir: Path, reference: Mapping[str, Any], label: str
) -> tuple[str, Path]:
    raw_path = reference.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        raise BaselineAuditError(f"{label}: artifact path required")
    relative = Path(raw_path)
    if relative.is_absolute() or ".." in relative.parts:
        raise BaselineAuditError(
            f"{label}: artifact path must remain inside run directory"
        )
    root = run_dir.resolve()
    artifact = (root / relative).resolve()
    try:
        artifact.relative_to(root)
    except ValueError as error:
        raise BaselineAuditError(
            f"{label}: artifact path escapes run directory"
        ) from error
    try:
        data = artifact.read_bytes()
    except OSError as error:
        raise BaselineAuditError(
            f"{label}: referenced artifact is unavailable"
        ) from error
    if type(reference.get("bytes")) is not int or reference["bytes"] != len(data):
        raise BaselineAuditError(f"{label}: artifact byte count mismatch")
    digest = reference.get("sha256")
    if not isinstance(digest, str) or hashlib.sha256(data).hexdigest() != digest:
        raise BaselineAuditError(f"{label}: artifact digest mismatch")
    return raw_path, artifact


def audit_baseline_run(
    run_directory: Path, *, expected_partition: str | None = None
) -> dict[str, Any]:
    """Verify one immutable BaselineRun and all files it binds.

    The return value is a small audit summary. No files are modified and no
    metric values are recomputed or interpreted.
    """
    run_dir = run_directory.resolve()
    if not run_dir.is_dir():
        raise BaselineAuditError("run directory is unavailable")
    baseline = _read_object(run_dir / "baseline-run.json", "BaselineRun")
    _validate(baseline, "baseline-run.v1.schema.json", "BaselineRun")
    _verify_digest(baseline, "baseline_run_sha256", "BaselineRun")
    if expected_partition is not None and baseline["partition"] != expected_partition:
        raise BaselineAuditError("BaselineRun partition does not match expectation")

    references = baseline["evidence_refs"]
    paths: dict[str, Path] = {}
    for index, reference in enumerate(references):
        path, resolved = _verify_artifact_ref(
            run_dir, reference, f"BaselineRun evidence_refs[{index}]"
        )
        if path in paths:
            raise BaselineAuditError("BaselineRun contains a duplicate artifact path")
        paths[path] = resolved

    manifest_path = paths.get("run-manifest.json")
    if manifest_path is None:
        raise BaselineAuditError("BaselineRun does not bind run-manifest.json")
    manifest = _read_object(manifest_path, "RunManifest")
    _validate(manifest, "run-manifest.v1.schema.json", "RunManifest")
    _verify_digest(manifest, "manifest_sha256", "RunManifest")
    if baseline["run_manifest_id"] != manifest["run_id"]:
        raise BaselineAuditError("BaselineRun run identity mismatch")
    if baseline["run_manifest_sha256"] != manifest["manifest_sha256"]:
        raise BaselineAuditError("BaselineRun RunManifest digest binding mismatch")
    if baseline["environment_id"] != manifest["environment_manifest_id"]:
        raise BaselineAuditError("BaselineRun environment identity mismatch")
    bindings = {
        "experiment_definition_id": "experiment_definition_id",
        "dataset_version": "dataset_version",
        "scenario_version": "scenario_version",
        "split_manifest_id": "split_manifest_id",
        "seed_set_id": "seed_set_id",
        "seeds": "seeds",
        "partition": "partition",
        "release_manifest_id": "release_manifest_id",
        "hardware_profile": "hardware_profile",
        "started_at": "started_at",
        "completed_at": "completed_at",
        "status": "status",
        "error": "error",
    }
    for baseline_field, manifest_field in bindings.items():
        if baseline[baseline_field] != manifest[manifest_field]:
            raise BaselineAuditError(f"BaselineRun {baseline_field} binding mismatch")
    if baseline["baseline_run_id"] != f"bl-{manifest['run_id']}":
        raise BaselineAuditError(
            "BaselineRun identity is not derived from run identity"
        )

    outputs = manifest["outputs"]
    if baseline["metric_results"] != outputs.get("metric_results", {}):
        raise BaselineAuditError("BaselineRun metrics differ from RunManifest outputs")
    output_refs = outputs.get("evidence_refs", [])
    if not isinstance(output_refs, list):
        raise BaselineAuditError("RunManifest output evidence_refs must be an array")
    baseline_refs = [
        reference
        for reference in references
        if reference.get("path") != "run-manifest.json"
    ]
    if baseline_refs != output_refs:
        raise BaselineAuditError("BaselineRun artifact references differ from outputs")

    return {
        "schema": "cap.baseline-run-audit/v1",
        "baseline_run_id": baseline["baseline_run_id"],
        "baseline_definition_id": baseline["baseline_definition_id"],
        "run_manifest_id": manifest["run_id"],
        "partition": baseline["partition"],
        "status": baseline["status"],
        "baseline_run_sha256": baseline["baseline_run_sha256"],
        "run_manifest_sha256": manifest["manifest_sha256"],
        "artifact_count": len(references),
        "integrity_verified": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path, nargs="+")
    parser.add_argument("--expected-partition", choices=("DEVELOPMENT", "CALIBRATION"))
    arguments = parser.parse_args(argv)
    try:
        results = [
            audit_baseline_run(
                run_directory,
                expected_partition=arguments.expected_partition,
            )
            for run_directory in arguments.run_directory
        ]
    except BaselineAuditError as error:
        print(f"baseline audit failed: {error}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {"schema": "cap.baseline-run-audit-report/v1", "runs": results},
            indent=2,
            sort_keys=True,
        )
    )
    return 0


__all__ = ["BaselineAuditError", "audit_baseline_run", "main"]


if __name__ == "__main__":
    raise SystemExit(main())
