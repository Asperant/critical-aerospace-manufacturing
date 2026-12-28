"""WP-RES-002 partition, seed namespace, and FINAL_TEST access governance."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

PARTITIONS = {"DEVELOPMENT", "CALIBRATION", "FINAL_TEST"}
NAMESPACES = {"DEV_SEEDS", "CAL_SEEDS", "FINAL_SEEDS"}
FINAL_OPERATION = "FINAL_EVALUATION"


class GovernanceError(ValueError):
    """A record or requested partition access violates research governance."""


def _object(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise GovernanceError(f"{name}: object required")
    return value


def _nonempty(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise GovernanceError(f"{name}: non-empty string required")
    return value


def content_sha256(record: Mapping[str, Any], digest_field: str) -> str:
    """Digest a record without its self-referential content digest field."""
    body = {key: value for key, value in record.items() if key != digest_field}
    encoded = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _verify_digest(record: Mapping[str, Any], field: str, name: str) -> None:
    digest = record.get(field)
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or any(char not in "0123456789abcdef" for char in digest)
    ):
        raise GovernanceError(f"{name}.{field}: lowercase SHA-256 required")
    if content_sha256(record, field) != digest:
        raise GovernanceError(f"{name}.{field}: content digest mismatch")


def partition_audit(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Return a deterministic audit; repeated entity or group IDs fail closed."""
    _object(manifest, "split manifest")
    if manifest.get("schema") != "cap.split-manifest/v1":
        raise GovernanceError("split manifest: unsupported schema")
    manifest_id = _nonempty(manifest.get("id"), "split manifest id")
    _nonempty(manifest.get("version"), f"{manifest_id}.version")
    _nonempty(manifest.get("dataset_version"), f"{manifest_id}.dataset_version")
    _verify_digest(manifest, "content_sha256", manifest_id)
    members = manifest.get("members")
    if not isinstance(members, list):
        raise GovernanceError("split manifest members: array required")

    by_partition: dict[str, list[dict[str, Any]]] = {
        name: [] for name in sorted(PARTITIONS)
    }
    entity_partitions: dict[str, set[str]] = {}
    entity_counts: dict[str, int] = {}
    group_partitions: dict[str, set[str]] = {}
    for index, raw in enumerate(members):
        member = _object(raw, f"members[{index}]")
        partition = member.get("partition")
        if partition not in PARTITIONS:
            raise GovernanceError(f"members[{index}].partition: unsupported partition")
        entity = _nonempty(member.get("entity_id"), f"members[{index}].entity_id")
        groups = member.get("group_ids")
        if not isinstance(groups, list) or any(
            not isinstance(item, str) or not item.strip() for item in groups
        ):
            raise GovernanceError(
                f"members[{index}].group_ids: non-empty string array required"
            )
        if len(groups) != len(set(groups)):
            raise GovernanceError(f"members[{index}].group_ids: duplicate group id")
        by_partition[partition].append(
            {"entity_id": entity, "group_ids": sorted(groups)}
        )
        entity_partitions.setdefault(entity, set()).add(partition)
        entity_counts[entity] = entity_counts.get(entity, 0) + 1
        for group in groups:
            group_partitions.setdefault(group, set()).add(partition)

    entity_overlap = [
        {"entity_id": entity, "partitions": sorted(partitions)}
        for entity, partitions in sorted(entity_partitions.items())
        if len(partitions) > 1
    ]
    group_overlap = [
        {"group_id": group, "partitions": sorted(partitions)}
        for group, partitions in sorted(group_partitions.items())
        if len(partitions) > 1
    ]
    duplicate_entities = sorted(
        entity for entity, count in entity_counts.items() if count > 1
    )
    sealed = manifest.get("state") == "SEALED"
    if manifest.get("state") not in {"DRAFT", "SEALED"}:
        raise GovernanceError("split manifest state: DRAFT or SEALED required")
    return {
        "schema": "cap.partition-audit/v1",
        "split_manifest_id": manifest_id,
        "state": "FAIL"
        if entity_overlap or duplicate_entities or group_overlap
        else "PASS",
        "sealed": sealed,
        "partition_counts": {
            key: len(by_partition[key]) for key in sorted(by_partition)
        },
        "entity_overlap": entity_overlap,
        "duplicate_entities": duplicate_entities,
        "group_overlap": group_overlap,
    }


def validate_seed_sets(seed_sets: Sequence[Mapping[str, Any]]) -> list[str]:
    """Validate namespace identities and zero numeric seed reuse across namespaces."""
    problems: list[str] = []
    namespace_seeds: dict[str, set[int]] = {}
    seen_ids: set[str] = set()
    for index, raw in enumerate(seed_sets):
        record = _object(raw, f"seed_sets[{index}]")
        if record.get("schema") != "cap.seed-set/v1":
            problems.append(f"seed_sets[{index}]: unsupported schema")
            continue
        try:
            seed_id = _nonempty(record.get("id"), f"seed_sets[{index}].id")
        except GovernanceError as error:
            problems.append(str(error))
            continue
        namespace = record.get("namespace")
        if namespace not in NAMESPACES:
            problems.append(f"{seed_id}: unsupported namespace {namespace!r}")
            continue
        if seed_id in seen_ids:
            problems.append(f"{seed_id}: duplicate seed-set id")
        seen_ids.add(seed_id)
        try:
            _verify_digest(record, "content_sha256", seed_id)
        except GovernanceError as error:
            problems.append(str(error))
        seeds = record.get("seeds")
        if (
            not isinstance(seeds, list)
            or not seeds
            or any(
                not isinstance(seed, int) or isinstance(seed, bool) or seed < 0
                for seed in seeds
            )
        ):
            problems.append(
                f"{seed_id}: seeds must be a non-empty array of non-negative integers"
            )
            continue
        if len(seeds) != len(set(seeds)):
            problems.append(f"{seed_id}: duplicate seed within namespace")
        namespace_seeds.setdefault(str(namespace), set()).update(seeds)
        if record.get("freeze_state") not in {"DRAFT", "FROZEN"}:
            problems.append(f"{seed_id}: freeze_state must be DRAFT or FROZEN")
        for field in ("purpose", "generator_version"):
            try:
                _nonempty(record.get(field), f"{seed_id}.{field}")
            except GovernanceError as error:
                problems.append(str(error))

    namespaces = sorted(namespace_seeds)
    for left_index, left in enumerate(namespaces):
        for right in namespaces[left_index + 1 :]:
            overlap = sorted(namespace_seeds[left] & namespace_seeds[right])
            if overlap:
                problems.append(f"{left}/{right}: overlapping seed values {overlap}")
    return sorted(problems)


def authorize_partition_access(
    *,
    partition: str,
    operation: str,
    split_manifest: Mapping[str, Any],
    seed_set: Mapping[str, Any],
    experiment_definition_id: str,
    protocol_freeze: Mapping[str, Any] | None,
) -> None:
    """Deny FINAL_TEST use except for an exact frozen confirmatory evaluation."""
    if partition not in PARTITIONS:
        raise GovernanceError(f"unsupported partition {partition!r}")
    if partition != "FINAL_TEST":
        return
    if operation != FINAL_OPERATION:
        raise GovernanceError(
            "FINAL_TEST is sealed from training, tuning, and selection"
        )
    split = _object(split_manifest, "split manifest")
    split_report = partition_audit(split)
    if split_report["state"] != "PASS" or split_report["duplicate_entities"]:
        raise GovernanceError(
            "FINAL_TEST access denied: split manifest has entity/group overlap"
        )
    if split.get("state") != "SEALED":
        raise GovernanceError("FINAL_TEST access requires a SEALED split manifest")
    seed = _object(seed_set, "seed set")
    if seed.get("schema") != "cap.seed-set/v1":
        raise GovernanceError("seed set: unsupported schema")
    _verify_digest(seed, "content_sha256", "seed set")
    if seed.get("namespace") != "FINAL_SEEDS" or seed.get("freeze_state") != "FROZEN":
        raise GovernanceError("FINAL_TEST access requires a FROZEN FINAL_SEEDS set")
    if validate_seed_sets([seed]):
        raise GovernanceError("FINAL_TEST access denied: invalid final seed set")
    if protocol_freeze is None:
        raise GovernanceError("FINAL_TEST access requires a frozen protocol")
    freeze = _object(protocol_freeze, "protocol freeze")
    if freeze.get("schema") != "cap.protocol-freeze/v1":
        raise GovernanceError("protocol freeze: unsupported schema")
    _nonempty(freeze.get("id"), "protocol freeze id")
    _nonempty(freeze.get("version"), "protocol freeze version")
    if freeze.get("state") != "FROZEN":
        raise GovernanceError("protocol freeze is not FROZEN")
    _verify_digest(freeze, "protocol_sha256", "protocol freeze")
    for field in (
        "hypotheses",
        "baseline_definitions",
        "seed_set_ids",
        "primary_metrics",
        "statistical_procedures",
        "stopping_rules",
    ):
        values = freeze.get(field)
        if (
            not isinstance(values, list)
            or not values
            or any(not isinstance(value, str) or not value.strip() for value in values)
        ):
            raise GovernanceError(
                f"protocol freeze {field}: non-empty string array required"
            )
    for field in (
        "dataset_versions",
        "scenario_versions",
        "secondary_metrics",
        "hard_gates",
        "exclusions",
    ):
        values = freeze.get(field)
        if not isinstance(values, list) or any(
            not isinstance(value, str) or not value.strip() for value in values
        ):
            raise GovernanceError(f"protocol freeze {field}: string array required")
    for field in ("mpid", "compute_budget"):
        if not isinstance(freeze.get(field), Mapping):
            raise GovernanceError(f"protocol freeze {field}: object required")
    bindings = freeze.get("bindings")
    if not isinstance(bindings, Mapping):
        raise GovernanceError("protocol freeze bindings are missing")
    expected = {
        "split_manifest_id": split.get("id"),
        "seed_set_id": seed.get("id"),
        "experiment_definition_id": experiment_definition_id,
    }
    if any(bindings.get(field) != value for field, value in expected.items()):
        raise GovernanceError(
            "protocol freeze does not exactly bind this final evaluation"
        )


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise GovernanceError(f"{path}: cannot read JSON ({error})") from None


def audit_directory(directory: Path) -> dict[str, Any]:
    """Audit versioned split-manifest and seed-set JSON files in a directory."""
    manifests: list[dict[str, Any]] = []
    seed_sets: list[dict[str, Any]] = []
    problems: list[str] = []
    for path in sorted(directory.rglob("*.json")):
        try:
            record = _object(_load_json(path), str(path))
            if record.get("schema") == "cap.split-manifest/v1":
                manifests.append(dict(record))
            elif record.get("schema") == "cap.seed-set/v1":
                seed_sets.append(dict(record))
            else:
                problems.append(f"{path}: unrecognized research governance record")
        except GovernanceError as error:
            problems.append(str(error))
    audits: list[dict[str, Any]] = []
    for manifest in manifests:
        try:
            audits.append(partition_audit(manifest))
        except GovernanceError as error:
            problems.append(str(error))
    problems.extend(validate_seed_sets(seed_sets))
    return {
        "schema": "cap.research-governance-audit/v1",
        "split_manifest_count": len(manifests),
        "seed_set_count": len(seed_sets),
        "split_audits": audits,
        "problems": sorted(problems),
        "state": "FAIL"
        if problems
        or any(
            audit["state"] == "FAIL" or audit["duplicate_entities"] for audit in audits
        )
        else "PASS",
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", choices=["audit"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    report = audit_directory(args.directory)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if report["state"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
