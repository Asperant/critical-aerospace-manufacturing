"""Non-owner reproduction check for RunManifests (WP-RES-001, REPRO-NONOWNER-001).

A reproduction is the same ExperimentDefinition executed again, ideally by a
different OS account from a clean checkout. ``compare_runs`` decides whether a
reproduction RunManifest reproduces an original one:

* both manifests verify (schema-shaped, ``manifest_sha256`` recomputes) and
  both runs SUCCEEDED from a clean working tree;
* every identity field matches: ExperimentDefinition digest, lane, executor,
  partition, dataset/scenario, split/seed/protocol identities and seeds,
  Release/Environment manifest digests, code revision, HardwareProfile binding
  and WorkloadProfile when present;
* the declared outputs match (deterministic lanes);
* every artifact listed in ``outputs.artifact_files`` has the same SHA-256.

The operator of each run is the OS owner of its ``run-manifest.json`` (separate
Linux accounts on the shared host). NON_OWNER is true only when the two owners
differ; the check never asserts who the owner is beyond that fact.

    python -m research_governance.reproduction ORIGINAL_RUN_DIR REPRODUCTION_RUN_DIR \
        [--require-non-owner] [--out FILE]

Exit 0 REPRODUCED, 1 NOT_REPRODUCED, 2 unreadable input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pwd
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from .governance import content_sha256

SCHEMA = "cap.reproduction-check/v1"
IDENTITY_FIELDS = (
    "experiment_definition_id",
    "experiment_definition_version",
    "experiment_definition_sha256",
    "lane",
    "executor_id",
    "partition",
    "dataset_version",
    "scenario_version",
    "split_manifest_id",
    "seed_set_id",
    "seeds",
    "protocol_freeze_id",
    "protocol_freeze_version",
    "protocol_sha256",
    "release_manifest_id",
    "release_manifest_sha256",
    "environment_manifest_id",
    "environment_manifest_sha256",
    "code_revision",
    "hardware_profile_binding",
    "workload_profile",
    "outputs",
)


class ReproductionError(RuntimeError):
    pass


def _owner(path: Path) -> str:
    uid = path.stat().st_uid
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return f"uid:{uid}"


def load_run(run_dir: Path) -> tuple[dict[str, Any], str]:
    path = run_dir / "run-manifest.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ReproductionError(f"{path}: {error}") from error
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema") != "cap.run-manifest/v1"
    ):
        raise ReproductionError(f"{path}: not a cap.run-manifest/v1")
    return cast(dict[str, Any], manifest), _owner(path)


def _artifact_digests(
    run_dir: Path, manifest: Mapping[str, Any]
) -> dict[str, str | None]:
    outputs = manifest.get("outputs")
    names = outputs.get("artifact_files", []) if isinstance(outputs, dict) else []
    digests: dict[str, str | None] = {}
    for name in cast(list[Any], names):
        target = (run_dir / str(name)).resolve()
        if run_dir.resolve() not in target.parents or not target.is_file():
            digests[str(name)] = None
        else:
            digests[str(name)] = hashlib.sha256(target.read_bytes()).hexdigest()
    return digests


def compare_runs(
    original_dir: Path, reproduction_dir: Path, *, require_non_owner: bool = False
) -> dict[str, Any]:
    original, original_owner = load_run(original_dir)
    reproduction, reproduction_owner = load_run(reproduction_dir)
    findings: list[str] = []
    for label, manifest in (("original", original), ("reproduction", reproduction)):
        if content_sha256(manifest, "manifest_sha256") != manifest.get(
            "manifest_sha256"
        ):
            findings.append(f"{label}: manifest_sha256 does not verify")
        if manifest.get("status") != "SUCCEEDED":
            findings.append(f"{label}: status {manifest.get('status')}")
        if manifest.get("working_tree_clean") is not True:
            findings.append(f"{label}: working tree not recorded clean")
    differing = [
        name for name in IDENTITY_FIELDS if original.get(name) != reproduction.get(name)
    ]
    findings.extend(f"identity field differs: {name}" for name in differing)
    original_artifacts = _artifact_digests(original_dir, original)
    reproduction_artifacts = _artifact_digests(reproduction_dir, reproduction)
    for name, digest in sorted(original_artifacts.items()):
        if digest is None or reproduction_artifacts.get(name) != digest:
            findings.append(f"artifact differs or missing: {name}")
    non_owner = original_owner != reproduction_owner
    if require_non_owner and not non_owner:
        findings.append(
            f"both runs are owned by {original_owner}; not a non-owner reproduction"
        )
    return {
        "schema": SCHEMA,
        "original": {
            "run_id": original.get("run_id"),
            "manifest_sha256": original.get("manifest_sha256"),
            "operator": original_owner,
        },
        "reproduction": {
            "run_id": reproduction.get("run_id"),
            "manifest_sha256": reproduction.get("manifest_sha256"),
            "operator": reproduction_owner,
        },
        "non_owner": non_owner,
        "identity_fields_compared": list(IDENTITY_FIELDS),
        "artifacts_compared": sorted(original_artifacts),
        "findings": findings,
        "result": "REPRODUCED" if not findings else "NOT_REPRODUCED",
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("original", type=Path)
    parser.add_argument("reproduction", type=Path)
    parser.add_argument("--require-non-owner", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    try:
        report = compare_runs(
            args.original, args.reproduction, require_non_owner=args.require_non_owner
        )
    except ReproductionError as error:
        print(json.dumps({"state": "ERROR", "error": str(error)}), file=sys.stderr)
        return 2
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report["result"] == "REPRODUCED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
