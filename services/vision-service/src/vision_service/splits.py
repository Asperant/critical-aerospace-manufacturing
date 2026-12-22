"""Vision SplitManifests, leakage detection and FINAL access guard (WP-VDATA-002).

FR-VIS-012 / NFR-DATA-002: train/calibration/final partitions are immutable,
identifiable and have zero prohibited entity/group overlap.

- A SplitManifest assigns every sample of exactly one DatasetVersion to TRAIN,
  CALIBRATION or FINAL_TEST, or excludes it with a reason. Assignment is at group
  level (01: random row split is not the default). The group unit is stated in the
  policy and stored per sample, so the detector checks what was actually frozen.
- Upstream official splits are preserved where the source has one (01 item 148):
  upstream ``test`` becomes FINAL_TEST, and upstream ``train`` is split into TRAIN
  and CALIBRATION by group hash.
- A DEV partition (CHG-105) may be carved out of TRAIN for model selection:
  ``fractions["DEV"]`` is the share of the TRAIN remainder, taken per label stratum
  in group-hash order, after TRAIN/CALIBRATION/FINAL_TEST are assigned exactly as
  without DEV. CALIBRATION and FINAL_TEST therefore stay identical to the manifest
  version the DEV split is derived from.
- Labels listed in ``train_excluded_labels`` (selected OOD families) never enter TRAIN.
- Manifests are digest-pinned in ``splits/index.json``. A sealed manifest also
  carries ``final_test_digest`` over its FINAL_TEST members and their sample hashes,
  so neither membership nor content can change silently.
- ``samples_for`` is the access guard: training purposes can never read FINAL_TEST,
  and FINAL_TEST is readable only for final evaluation of a sealed manifest.

``python -m vision_service.splits <datasets-root>`` prints the leakage report of
every committed manifest and exits non-zero on any finding.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from vision_service.datasets import (
    DatasetGovernanceError,
    DatasetVersion,
    load_catalog,
    record_digest,
)

SPLIT_SCHEMA = "vision.split-manifest/v1"
SPLIT_INDEX_SCHEMA = "vision.split-manifest-index/v1"
PARTITIONS = ("TRAIN", "CALIBRATION", "DEV", "FINAL_TEST")
PURPOSES: dict[str, frozenset[str]] = {
    "TRAINING": frozenset({"TRAIN"}),
    "CALIBRATION": frozenset({"CALIBRATION"}),
    "MODEL_SELECTION": frozenset({"TRAIN", "CALIBRATION", "DEV"}),
    "FINAL_EVALUATION": frozenset({"FINAL_TEST"}),
}
STRATEGIES = frozenset({"GROUP_HASH", "UPSTREAM_OFFICIAL_THEN_GROUP_HASH"})
SPLIT_FIELDS = frozenset(
    {
        "schema",
        "split_id",
        "version",
        "dataset_version",
        "policy",
        "assignments",
        "excluded",
        "sealed",
        "final_test_digest",
        "creator",
        "source_commit",
    }
)
POLICY_FIELDS = frozenset(
    {
        "strategy",
        "group_unit",
        "seed",
        "fractions",
        "upstream_final",
        "train_excluded_labels",
        "rationale",
    }
)
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")


class SplitGovernanceError(ValueError):
    """A SplitManifest is invalid, leaks, or is used against its access policy."""


class FinalPartitionAccessError(SplitGovernanceError):
    """A purpose requested a partition it may not read (e.g. FINAL_TEST for training)."""


@dataclass(frozen=True)
class Assignment:
    sample: str
    group: str
    partition: str


@dataclass(frozen=True)
class SplitManifest:
    split_id: str
    version: int
    dataset_version: str
    policy: Mapping[str, Any]
    assignments: tuple[Assignment, ...]
    excluded: tuple[Mapping[str, str], ...]
    sealed: bool
    final_test_digest: str | None

    @property
    def key(self) -> str:
        return f"{self.split_id}@{self.version}"

    def members(self, partition: str) -> tuple[str, ...]:
        return tuple(a.sample for a in self.assignments if a.partition == partition)


@dataclass(frozen=True)
class Finding:
    code: str
    detail: str
    count: int

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "detail": self.detail, "count": self.count}


# --- building -----------------------------------------------------------------


def _unit_hash(seed: int, group: str) -> float:
    digest = hashlib.sha256(f"{seed}:{group}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def group_of(sample: str, group_unit: str) -> str:
    """Group key per policy unit. ``image``: one physical image per group, upstream
    split prefix removed so the same image id in two upstream splits collides."""
    if group_unit == "image":
        return sample.rsplit("/", 1)[-1]
    raise SplitGovernanceError("policy: unsupported group_unit")


def build_assignments(
    version: DatasetVersion, policy: Mapping[str, Any]
) -> tuple[Assignment, ...]:
    """Deterministic group-level assignment of every sample of ``version``."""
    _check_policy(policy)
    seed = int(policy["seed"])
    fractions = cast(Mapping[str, float], policy["fractions"])
    excluded_labels = set(cast(list[str], policy["train_excluded_labels"]))
    upstream_final = cast(str | None, policy["upstream_final"])
    labels_by_group: dict[str, set[str]] = defaultdict(set)
    groups: dict[str, str] = {}
    for sample in version.samples:
        group = group_of(sample["name"], str(policy["group_unit"]))
        groups[sample["name"]] = group
        labels_by_group[group].add(sample["label"])
    result: list[Assignment] = []
    for sample in version.samples:
        name, group = sample["name"], groups[sample["name"]]
        u = _unit_hash(seed, group)
        calibration = float(fractions.get("CALIBRATION", 0.0))
        final = float(fractions.get("FINAL_TEST", 0.0))
        if upstream_final is not None:
            if name.startswith(f"{upstream_final}/"):
                partition = "FINAL_TEST"
            else:
                partition = "CALIBRATION" if u < calibration else "TRAIN"
        elif u < final:
            partition = "FINAL_TEST"
        elif u < final + calibration:
            partition = "CALIBRATION"
        else:
            partition = "TRAIN"
        if partition == "TRAIN" and labels_by_group[group] & excluded_labels:
            # Selected OOD families stay out of training; split them by the same hash.
            partition = "FINAL_TEST" if u < 0.5 else "CALIBRATION"
        result.append(Assignment(name, group, partition))
    dev = float(fractions.get("DEV", 0.0))
    if dev > 0.0:
        dev_groups = _dev_groups(result, labels_by_group, seed, dev)
        result = [
            Assignment(a.sample, a.group, "DEV") if a.group in dev_groups else a
            for a in result
        ]
    return tuple(result)


def _dev_groups(
    assignments: Sequence[Assignment],
    labels_by_group: Mapping[str, set[str]],
    seed: int,
    fraction: float,
) -> set[str]:
    """TRAIN groups moved to DEV: per label stratum, the lowest group hashes."""
    strata: dict[tuple[str, ...], set[str]] = defaultdict(set)
    for a in assignments:
        if a.partition == "TRAIN":
            strata[tuple(sorted(labels_by_group[a.group]))].add(a.group)
    chosen: set[str] = set()
    for groups in strata.values():
        ordered = sorted(groups, key=lambda g: (_unit_hash(seed + 1, g), g))
        chosen.update(ordered[: round(fraction * len(ordered))])
    return chosen


def final_test_digest(
    assignments: Iterable[Assignment], version: DatasetVersion
) -> str:
    hashes = {s["name"]: s["sha256"] for s in version.samples}
    lines = sorted(
        f"{a.sample}\t{hashes.get(a.sample, '-')}"
        for a in assignments
        if a.partition == "FINAL_TEST"
    )
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


# --- leakage detection ---------------------------------------------------------


def detect_leakage(
    assignments: Sequence[Assignment],
    version: DatasetVersion,
    excluded: Sequence[Mapping[str, str]] = (),
    train_excluded_labels: Iterable[str] = (),
) -> list[Finding]:
    """Every prohibited overlap between partitions (NFR-DATA-002 / TEST-DATA-SPLITLEAK).

    Checks sample overlap, group overlap, identical content across partitions,
    excluded labels in TRAIN, and that every sample is assigned or excluded exactly
    once. Findings carry counts and at most three example names.
    """
    findings: list[Finding] = []

    def add(code: str, items: list[str]) -> None:
        if items:
            findings.append(Finding(code, ", ".join(sorted(items)[:3]), len(items)))

    known = {s["name"]: s for s in version.samples}
    add(
        "PARTITION_INVALID",
        [a.sample for a in assignments if a.partition not in PARTITIONS],
    )
    partitions_of: dict[str, set[str]] = defaultdict(set)
    count = Counter(a.sample for a in assignments)
    for a in assignments:
        partitions_of[a.sample].add(a.partition)
    add("SAMPLE_ASSIGNED_TWICE", [s for s, n in count.items() if n > 1])
    add(
        "SAMPLE_OVERLAP",
        [s for s, parts in partitions_of.items() if len(parts) > 1],
    )
    group_parts: dict[str, set[str]] = defaultdict(set)
    for a in assignments:
        group_parts[a.group].add(a.partition)
    add("GROUP_OVERLAP", [g for g, parts in group_parts.items() if len(parts) > 1])
    content_parts: dict[str, set[str]] = defaultdict(set)
    for a in assignments:
        if a.sample in known:
            content_parts[known[a.sample]["sha256"]].add(a.partition)
    add(
        "DUPLICATE_CONTENT_ACROSS_PARTITIONS",
        [h[:12] for h, parts in content_parts.items() if len(parts) > 1],
    )
    banned = set(train_excluded_labels)
    add(
        "EXCLUDED_LABEL_IN_TRAIN",
        [
            a.sample
            for a in assignments
            if a.partition == "TRAIN"
            and a.sample in known
            and known[a.sample]["label"] in banned
        ],
    )
    excluded_names = [e["sample"] for e in excluded]
    add("UNKNOWN_SAMPLE", [s for s in [*count, *excluded_names] if s not in known])
    add("EXCLUDED_AND_ASSIGNED", [s for s in excluded_names if s in count])
    covered = set(count) | set(excluded_names)
    add("UNASSIGNED_SAMPLE", [s for s in known if s not in covered])
    return findings


# --- loading --------------------------------------------------------------------


def _fail(message: str) -> SplitGovernanceError:
    return SplitGovernanceError(message)


def _check_policy(policy: Mapping[str, Any]) -> None:
    if frozenset(policy) != POLICY_FIELDS:
        raise _fail("policy: fields invalid")
    if policy["strategy"] not in STRATEGIES:
        raise _fail("policy: unknown strategy")
    if type(policy["seed"]) is not int:
        raise _fail("policy: integer seed required")
    fractions = policy["fractions"]
    if not isinstance(fractions, dict) or not set(cast(dict[str, Any], fractions)) <= {
        "CALIBRATION",
        "FINAL_TEST",
        "DEV",
    }:
        raise _fail("policy: fractions for CALIBRATION/FINAL_TEST/DEV only")
    shares = cast(dict[str, Any], fractions)
    if (
        any(
            type(v) not in (int, float) or not 0.0 <= float(v) < 1.0
            for v in shares.values()
        )
        or float(shares.get("CALIBRATION", 0.0)) + float(shares.get("FINAL_TEST", 0.0))
        >= 1.0
        or float(shares.get("DEV", 0.0)) > 0.5
    ):
        raise _fail("policy: fractions must leave a TRAIN share (DEV at most 0.5)")
    upstream = policy["upstream_final"]
    if (policy["strategy"] == "GROUP_HASH") != (upstream is None):
        raise _fail("policy: upstream_final only with the upstream strategy")
    if not isinstance(policy["train_excluded_labels"], list):
        raise _fail("policy: train_excluded_labels list required")


def _assignments(value: object) -> tuple[Assignment, ...]:
    if not isinstance(value, list) or not value:
        raise _fail("assignments: non-empty list required")
    result: list[Assignment] = []
    for raw in cast(list[object], value):
        if not isinstance(raw, list) or len(cast(list[object], raw)) != 3:
            raise _fail("assignments: [sample, group, partition] entries required")
        sample, group, partition = cast(list[object], raw)
        if not all(isinstance(v, str) and v for v in (sample, group, partition)):
            raise _fail("assignments: string fields required")
        result.append(
            Assignment(cast(str, sample), cast(str, group), cast(str, partition))
        )
    return tuple(result)


def load_split(path: Path, versions: Mapping[str, DatasetVersion]) -> SplitManifest:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise _fail("split manifest: unreadable JSON") from None
    if not isinstance(record, dict):
        raise _fail("split manifest: object required")
    record = cast(dict[str, Any], record)
    if frozenset(record) != SPLIT_FIELDS or record["schema"] != SPLIT_SCHEMA:
        raise _fail("split manifest: schema or fields invalid")
    split_id, version = record["split_id"], record["version"]
    if not isinstance(split_id, str) or not _SLUG.match(split_id):
        raise _fail("split_id: invalid")
    if type(version) is not int or version < 1:
        raise _fail("version: positive int required")
    if path.parent.name != split_id or path.stem != str(version):
        raise _fail("split manifest: file location differs from identity")
    dataset = versions.get(str(record["dataset_version"]))
    if dataset is None:
        raise _fail("dataset_version: not a pinned DatasetVersion")
    if not _COMMIT.match(str(record["source_commit"])):
        raise _fail("source_commit: full git SHA required")
    policy = cast(dict[str, Any], record["policy"])
    if not isinstance(record["policy"], dict):
        raise _fail("policy: object required")
    _check_policy(policy)
    assignments = _assignments(record["assignments"])
    excluded_raw = record["excluded"]
    if not isinstance(excluded_raw, list) or not all(
        isinstance(e, dict) and set(cast(dict[str, Any], e)) == {"sample", "reason"}
        for e in cast(list[object], excluded_raw)
    ):
        raise _fail("excluded: list of {sample, reason} required")
    excluded = tuple(cast(list[dict[str, str]], excluded_raw))
    findings = detect_leakage(
        assignments, dataset, excluded, cast(list[str], policy["train_excluded_labels"])
    )
    if findings:
        codes = ", ".join(sorted({f.code for f in findings}))
        raise _fail(f"split manifest leaks or is incomplete: {codes}")
    sealed = record["sealed"]
    digest = record["final_test_digest"]
    if type(sealed) is not bool:
        raise _fail("sealed: bool required")
    if sealed and digest != final_test_digest(assignments, dataset):
        raise _fail("final_test_digest: differs from the FINAL_TEST members")
    if not sealed and digest is not None:
        raise _fail("final_test_digest: only on a sealed manifest")
    return SplitManifest(
        split_id=split_id,
        version=version,
        dataset_version=dataset.key,
        policy=policy,
        assignments=assignments,
        excluded=excluded,
        sealed=sealed,
        final_test_digest=cast(str | None, digest),
    )


def load_splits(root: Path) -> dict[str, SplitManifest]:
    """Load every pinned manifest under ``root/splits`` against the dataset catalog."""
    try:
        _, versions = load_catalog(root)
    except DatasetGovernanceError as exc:
        raise _fail(f"dataset catalog: {exc}") from None
    index_path = root / "splits" / "index.json"
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise _fail("split index: unreadable JSON") from None
    if not isinstance(index, dict) or set(cast(dict[str, Any], index)) != {
        "schema",
        "manifests",
    }:
        raise _fail("split index: schema invalid")
    index = cast(dict[str, Any], index)
    pins = index["manifests"]
    if index["schema"] != SPLIT_INDEX_SCHEMA or not isinstance(pins, dict):
        raise _fail("split index: schema invalid")
    pins = cast(dict[str, str], pins)
    files = {f"{p.parent.name}@{p.stem}": p for p in (root / "splits").glob("*/*.json")}
    if set(files) != set(pins):
        raise _fail("split index: every manifest must be pinned and present")
    result: dict[str, SplitManifest] = {}
    for key, path in sorted(files.items()):
        if record_digest(path) != pins[key]:
            raise _fail("split manifest: content differs from its pinned digest")
        result[key] = load_split(path, versions)
    return result


# --- access guard ---------------------------------------------------------------


def samples_for(split: SplitManifest, purpose: str, partition: str) -> tuple[str, ...]:
    """The only sanctioned way to read partition members for a purpose."""
    allowed = PURPOSES.get(purpose)
    if allowed is None:
        raise FinalPartitionAccessError("unknown purpose")
    if partition not in allowed:
        raise FinalPartitionAccessError(f"{purpose} may not read {partition}")
    if partition == "FINAL_TEST" and not split.sealed:
        raise FinalPartitionAccessError(
            "FINAL_TEST is readable only from a sealed manifest"
        )
    return split.members(partition)


def require_no_final(split: SplitManifest, used_for_training: Iterable[str]) -> None:
    """Fail closed when a training input list contains any FINAL_TEST member."""
    final = set(split.members("FINAL_TEST"))
    leaked = sorted(set(used_for_training) & final)
    if leaked:
        raise FinalPartitionAccessError(
            f"{len(leaked)} FINAL_TEST sample(s) in a training input"
        )


# --- serialization and report ----------------------------------------------------


def dump_manifest(record: Mapping[str, Any]) -> str:
    """Stable JSON: one assignment per line keeps large manifests reviewable."""
    head = {k: v for k, v in record.items() if k != "assignments"}
    lines = ",\n".join(
        "    " + json.dumps(list(a), ensure_ascii=False) for a in record["assignments"]
    )
    body = json.dumps(head, indent=2, ensure_ascii=False)
    return body[:-2] + ',\n  "assignments": [\n' + lines + "\n  ]\n}\n"


def report(root: Path) -> dict[str, Any]:
    try:
        splits = load_splits(root)
        _, versions = load_catalog(root)
    except (SplitGovernanceError, DatasetGovernanceError) as exc:
        return {
            "schema": "vision.split-report/v1",
            "status": "FAILED",
            "error": str(exc),
        }
    out: dict[str, Any] = {}
    for key, split in splits.items():
        labels = {
            s["name"]: s["label"] for s in versions[split.dataset_version].samples
        }
        table: dict[str, dict[str, int]] = {}
        for partition in PARTITIONS:
            members = split.members(partition)
            table[partition] = dict(sorted(Counter(labels[m] for m in members).items()))
        out[key] = {
            "dataset_version": split.dataset_version,
            "strategy": split.policy["strategy"],
            "sealed": split.sealed,
            "partitions": table,
            "excluded": len(split.excluded),
            "leakage_findings": [],
        }
    return {"schema": "vision.split-report/v1", "status": "OK", "manifests": out}


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python -m vision_service.splits <datasets-root>")
        return 2
    result = report(Path(args[0]))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())
