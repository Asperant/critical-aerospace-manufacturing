"""Vision dataset governance: rights register and DatasetVersion records (WP-VDATA-001).

FR-VIS-011 (synthetic and third-party/public data stay provenance-distinguishable),
NFR-DATA-006 (every dataset used for a formal claim names source, version and
rights status), 02 "DatasetVersion immutability" and "Dataset Supply Chain".

Records live as JSON under ``services/vision-service/datasets``:

- ``rights-register.json`` lists candidate external sources with the licence status
  actually verified on the official page. Unread or unlicensed sources are recorded
  as such, never guessed.
- ``versions/<dataset_id>/<version>.json`` are DatasetVersion records. A published
  version is never edited: ``index.json`` pins the SHA-256 of every record, and a
  correction is a new version with ``parent_version``.

A URL is never dataset identity (SC-INV-17). Data whose rights are not verified, or
whose labels are Oracle-derived, is never admissible as a core (product) dependency.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

REGISTER_SCHEMA = "vision.dataset-rights-register/v1"
VERSION_SCHEMA = "vision.dataset-version/v1"
INDEX_SCHEMA = "vision.dataset-version-index/v1"

PROVENANCE_CLASSES = frozenset({"SYNTHETIC", "PUBLIC"})
# VERIFIED: licence read on the official source. NO_EXPLICIT_LICENCE: official
# source read, no licence stated. UNVERIFIED: official source could not be read.
LICENCE_STATUSES = frozenset({"VERIFIED", "NO_EXPLICIT_LICENCE", "UNVERIFIED"})
USE_TERMS = frozenset({"ALLOWED", "RESTRICTED", "UNSTATED", "UNKNOWN"})
LABEL_PROVENANCE = frozenset(
    {"EXTERNAL", "HUMAN_REVIEWED", "SYNTHETIC", "ORACLE_DERIVED"}
)
OWNED_LICENCE = "PROJECT-OWNED-SYNTHETIC"

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

VERSION_FIELDS = frozenset(
    {
        "schema",
        "dataset_id",
        "version",
        "modality",
        "provenance_class",
        "parent_version",
        "source_datasets",
        "licence",
        "label_provenance",
        "annotation_schema_version",
        "preprocessing",
        "split_manifest",
        "generator",
        "sample_count",
        "class_distribution",
        "samples",
        "content_hash",
        "creator",
        "source_commit",
        "data_location",
    }
)


class DatasetGovernanceError(ValueError):
    """A dataset record violates governance. Messages name fields, not data."""


@dataclass(frozen=True)
class RightsEntry:
    source_id: str
    name: str
    licence_status: str
    licence: str | None
    commercial_use: str
    redistribution: str
    annotation: str
    citation: str | None
    checked_on: str
    checked_source: str
    finding: str

    @property
    def core_dependency_allowed(self) -> bool:
        """Only a licence read on the official source can back a core dependency."""
        return self.licence_status == "VERIFIED"


@dataclass(frozen=True)
class DatasetVersion:
    dataset_id: str
    version: int
    provenance_class: str
    parent_version: int | None
    source_datasets: tuple[str, ...]
    licence: tuple[str, ...]
    label_provenance: str
    sample_count: int
    class_distribution: Mapping[str, int]
    content_hash: str
    generator: Mapping[str, Any] | None
    samples: tuple[Mapping[str, str], ...]

    @property
    def key(self) -> str:
        return f"{self.dataset_id}@{self.version}"


def _fail(message: str) -> DatasetGovernanceError:
    return DatasetGovernanceError(message)


def _read_json(path: Path, what: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise _fail(f"{what}: unreadable JSON") from None
    if not isinstance(value, dict):
        raise _fail(f"{what}: object required")
    return cast(dict[str, Any], value)


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _fail(f"{field}: non-empty string required")
    return value


def _not_url(value: str, field: str) -> str:
    if "://" in value:
        raise _fail(f"{field}: a URL is never dataset identity")
    return value


def load_register(path: Path) -> dict[str, RightsEntry]:
    document = _read_json(path, "rights register")
    if set(document) != {"schema", "sources"} or document["schema"] != REGISTER_SCHEMA:
        raise _fail("rights register: schema or fields invalid")
    sources = document["sources"]
    if not isinstance(sources, list) or not sources:
        raise _fail("rights register: sources required")
    fields = {
        "source_id",
        "name",
        "licence_status",
        "licence",
        "commercial_use",
        "redistribution",
        "annotation",
        "citation",
        "checked_on",
        "checked_source",
        "finding",
    }
    register: dict[str, RightsEntry] = {}
    for raw in cast(list[object], sources):
        if not isinstance(raw, dict) or set(cast(dict[str, Any], raw)) != fields:
            raise _fail("rights register entry: fields invalid")
        item = cast(dict[str, Any], raw)
        source_id = _not_url(_text(item["source_id"], "source_id"), "source_id")
        if not _SLUG.match(source_id) or source_id in register:
            raise _fail("source_id: invalid or duplicate")
        status = item["licence_status"]
        if status not in LICENCE_STATUSES:
            raise _fail("licence_status: unknown status")
        licence = item["licence"]
        if status == "VERIFIED":
            licence = _text(licence, "licence")
        elif licence is not None:
            raise _fail("licence: only a VERIFIED status may name a licence")
        if (
            item["commercial_use"] not in USE_TERMS
            or item["redistribution"] not in USE_TERMS
        ):
            raise _fail("commercial_use/redistribution: unknown term")
        if status == "UNVERIFIED" and (
            item["commercial_use"] != "UNKNOWN" or item["redistribution"] != "UNKNOWN"
        ):
            raise _fail("UNVERIFIED source: use terms must be UNKNOWN")
        if not _DATE.match(_text(item["checked_on"], "checked_on")):
            raise _fail("checked_on: YYYY-MM-DD required")
        citation = item["citation"]
        if citation is not None:
            citation = _text(citation, "citation")
        register[source_id] = RightsEntry(
            source_id=source_id,
            name=_text(item["name"], "name"),
            licence_status=status,
            licence=cast(str | None, licence),
            commercial_use=item["commercial_use"],
            redistribution=item["redistribution"],
            annotation=_text(item["annotation"], "annotation"),
            citation=cast(str | None, citation),
            checked_on=item["checked_on"],
            checked_source=_text(item["checked_source"], "checked_source"),
            finding=_text(item["finding"], "finding"),
        )
    return register


def content_hash(samples: tuple[Mapping[str, str], ...]) -> str:
    """Order-independent hash of the sample manifest (name, sha256, label)."""
    lines = sorted(f"{s['name']}\t{s['sha256']}\t{s['label']}" for s in samples)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def record_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _samples(value: object) -> tuple[Mapping[str, str], ...]:
    if not isinstance(value, list) or not value:
        raise _fail("samples: non-empty list required")
    result: list[Mapping[str, str]] = []
    names: set[str] = set()
    for raw in cast(list[object], value):
        if not isinstance(raw, dict) or set(cast(dict[str, Any], raw)) != {
            "name",
            "sha256",
            "label",
        }:
            raise _fail("samples: name, sha256 and label required")
        item = cast(dict[str, Any], raw)
        name = _not_url(_text(item["name"], "samples/name"), "samples/name")
        if name in names or not _SHA256.match(str(item["sha256"])):
            raise _fail("samples: duplicate name or invalid sha256")
        names.add(name)
        result.append(
            {
                "name": name,
                "sha256": item["sha256"],
                "label": _text(item["label"], "samples/label"),
            }
        )
    return tuple(result)


def load_version(path: Path, register: Mapping[str, RightsEntry]) -> DatasetVersion:
    record = _read_json(path, "dataset version")
    if frozenset(record) != VERSION_FIELDS or record["schema"] != VERSION_SCHEMA:
        raise _fail("dataset version: schema or fields invalid")
    dataset_id = _not_url(_text(record["dataset_id"], "dataset_id"), "dataset_id")
    version = record["version"]
    if not _SLUG.match(dataset_id) or type(version) is not int or version < 1:
        raise _fail("dataset_id/version: invalid identity")
    if path.parent.name != dataset_id or path.stem != str(version):
        raise _fail("dataset version: file location differs from identity")
    parent = record["parent_version"]
    if parent is not None and (type(parent) is not int or not 1 <= parent < version):
        raise _fail("parent_version: must be an earlier version of this dataset")

    provenance = record["provenance_class"]
    if provenance not in PROVENANCE_CLASSES:
        raise _fail("provenance_class: SYNTHETIC or PUBLIC required")
    label_provenance = record["label_provenance"]
    if label_provenance not in LABEL_PROVENANCE:
        raise _fail("label_provenance: unknown class")
    sources = record["source_datasets"]
    if not isinstance(sources, list) or not all(
        isinstance(s, str) for s in cast(list[object], sources)
    ):
        raise _fail("source_datasets: list of source ids required")
    source_ids = tuple(cast(list[str], sources))
    generator = record["generator"]
    licence = record["licence"]
    if not isinstance(licence, list) or not all(
        isinstance(item, str) for item in cast(list[object], licence)
    ):
        raise _fail("licence: list required")
    licence_ids = tuple(cast(list[str], licence))

    if provenance == "SYNTHETIC":
        # Owned synthetic data: generator provenance replaces external sources.
        if source_ids or label_provenance != "SYNTHETIC":
            raise _fail("SYNTHETIC: no external sources and SYNTHETIC labels required")
        if licence_ids != (OWNED_LICENCE,):
            raise _fail("SYNTHETIC: licence must be the project-owned licence")
        if not isinstance(generator, dict) or set(cast(dict[str, Any], generator)) != {
            "entrypoint",
            "version",
            "config",
            "seeds",
        }:
            raise _fail(
                "SYNTHETIC: generator entrypoint, version, config, seeds required"
            )
    else:
        if not source_ids or generator is not None:
            raise _fail("PUBLIC: source datasets required and no generator")
        if label_provenance == "SYNTHETIC":
            raise _fail("PUBLIC: labels cannot be SYNTHETIC")
        unknown = [s for s in source_ids if s not in register]
        if unknown:
            raise _fail("source_datasets: not in the rights register")
        expected = tuple(
            sorted(
                {register[s].licence or register[s].licence_status for s in source_ids}
            )
        )
        if tuple(sorted(licence_ids)) != expected:
            raise _fail("licence: differs from the rights register")

    samples = _samples(record["samples"])
    counts = Counter(s["label"] for s in samples)
    distribution = record["class_distribution"]
    if record["sample_count"] != len(samples) or distribution != dict(counts):
        raise _fail("sample_count/class_distribution: differ from the samples")
    if record["content_hash"] != content_hash(samples):
        raise _fail("content_hash: differs from the sample manifest")
    _text(record["modality"], "modality")
    _text(record["annotation_schema_version"], "annotation_schema_version")
    _text(record["creator"], "creator")
    _not_url(_text(record["data_location"], "data_location"), "data_location")
    if not _COMMIT.match(str(record["source_commit"])):
        raise _fail("source_commit: full git SHA required")
    if record["split_manifest"] is not None:
        _text(record["split_manifest"], "split_manifest")
    if record["preprocessing"] is not None:
        _text(record["preprocessing"], "preprocessing")
    return DatasetVersion(
        dataset_id=dataset_id,
        version=version,
        provenance_class=provenance,
        parent_version=parent,
        source_datasets=source_ids,
        licence=licence_ids,
        label_provenance=label_provenance,
        sample_count=len(samples),
        class_distribution=dict(counts),
        content_hash=record["content_hash"],
        generator=cast(Mapping[str, Any] | None, generator),
        samples=samples,
    )


def load_catalog(
    root: Path,
) -> tuple[dict[str, RightsEntry], dict[str, DatasetVersion]]:
    """Load the register and every version; enforce index pinning and references."""
    register = load_register(root / "rights-register.json")
    index = _read_json(root / "index.json", "dataset index")
    if set(index) != {"schema", "versions"} or index["schema"] != INDEX_SCHEMA:
        raise _fail("dataset index: schema or fields invalid")
    pinned = index["versions"]
    if not isinstance(pinned, dict):
        raise _fail("dataset index: versions object required")
    pins = cast(dict[str, object], pinned)
    versions: dict[str, DatasetVersion] = {}
    for path in sorted((root / "versions").glob("*/*.json")):
        item = load_version(path, register)
        if pins.get(item.key) != record_digest(path):
            raise _fail("dataset version: record differs from its pinned digest")
        versions[item.key] = item
    if set(pins) != set(versions):
        raise _fail("dataset index: pinned and present versions differ")
    for item in versions.values():
        if (
            item.parent_version is not None
            and f"{item.dataset_id}@{item.parent_version}" not in versions
        ):
            raise _fail("parent_version: referenced version is missing")
    return register, versions


def core_dependency_admissible(
    item: DatasetVersion, register: Mapping[str, RightsEntry]
) -> bool:
    """Ambiguous rights or Oracle-derived labels never back a product dependency."""
    if item.label_provenance == "ORACLE_DERIVED":
        return False
    return all(register[s].core_dependency_allowed for s in item.source_datasets)


def require_core_admissible(
    item: DatasetVersion, register: Mapping[str, RightsEntry]
) -> None:
    if not core_dependency_admissible(item, register):
        raise _fail("dataset version: not admissible as a core dependency")


def regenerate(
    item: DatasetVersion, generators: Mapping[str, Callable[..., list[Any]]]
) -> str:
    """Re-run a SYNTHETIC generator and return the content hash it produces."""
    if item.generator is None:
        raise _fail("regenerate: only SYNTHETIC versions have a generator")
    entrypoint = str(item.generator["entrypoint"])
    if entrypoint not in generators:
        raise _fail("regenerate: generator entrypoint is not registered")
    produced = generators[entrypoint](**cast(dict[str, Any], item.generator["config"]))
    samples = tuple(_produced_sample(image) for image in produced)
    return content_hash(samples)


def _produced_sample(image: Any) -> Mapping[str, str]:
    """Sample identity of a generated image.

    Generators whose images carry their own ``label`` and ``digest`` (e.g. the
    SV-family generator, whose digest also covers masks and boxes) use them; the
    binary smoke sample is labelled from its planted-defect flag over the PNG hash.
    """
    label = getattr(image, "label", None)
    digest = getattr(image, "digest", None)
    if isinstance(label, str) and isinstance(digest, str):
        return {"name": image.name, "sha256": digest, "label": label}
    return {
        "name": image.name,
        "sha256": hashlib.sha256(image.png).hexdigest(),
        "label": "defect" if image.expects_candidates else "no_defect",
    }


def catalog_report(root: Path) -> dict[str, Any]:
    """Health surface of the dataset catalog (NFR-DATA-006 provenance coverage).

    Never raises for a governance failure: the report carries ``status=FAILED`` and
    the field-only error, so CI and operators see why the catalog is unusable.
    """
    try:
        register, versions = load_catalog(root)
    except DatasetGovernanceError as exc:
        return {
            "schema": "vision.dataset-catalog-report/v1",
            "status": "FAILED",
            "error": str(exc),
        }
    identified = [
        item
        for item in versions.values()
        if item.licence
        and (item.provenance_class == "SYNTHETIC" or item.source_datasets)
    ]
    statuses = Counter(entry.licence_status for entry in register.values())
    return {
        "schema": "vision.dataset-catalog-report/v1",
        "status": "OK",
        "dataset_versions": len(versions),
        "provenance_identified_percent": (
            100.0 * len(identified) / len(versions) if versions else 100.0
        ),
        "by_provenance_class": dict(
            Counter(item.provenance_class for item in versions.values())
        ),
        "core_admissible_versions": sorted(
            item.key
            for item in versions.values()
            if core_dependency_admissible(item, register)
        ),
        "rights_register_sources": len(register),
        "rights_by_status": dict(sorted(statuses.items())),
        "core_dependency_allowed_sources": sorted(
            key for key, entry in register.items() if entry.core_dependency_allowed
        ),
    }


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m vision_service.datasets",
        description="Validate the Vision dataset catalog and print its report.",
    )
    parser.add_argument(
        "root", type=Path, nargs="?", default=Path("services/vision-service/datasets")
    )
    args = parser.parse_args(argv)
    report = catalog_report(args.root)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
