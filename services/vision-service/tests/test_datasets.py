"""Vision dataset governance (WP-VDATA-001; FR-VIS-011, NFR-DATA-006).

INSP-VIS-DATASET, CI part (TEST-VDATA-001-001): the committed rights register and
DatasetVersion records load, every version is pinned, references resolve, synthetic
data regenerates to its recorded content hash, and ambiguous-rights or Oracle-derived
data is never admissible as a core dependency. Each negative case starts from the
committed record and changes one field.
"""

from __future__ import annotations

import copy
import json
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from vision_service import smoke, synthetic
from vision_service.datasets import (
    DatasetGovernanceError,
    content_hash,
    core_dependency_admissible,
    load_catalog,
    load_register,
    load_version,
    record_digest,
    regenerate,
    require_core_admissible,
)

ROOT = Path(__file__).resolve().parents[1] / "datasets"
SYNTHETIC = "vision-smoke-synthetic@1"
SV = "vision-synthetic-sv@1"
KSDD2 = "kolektorsdd2@1"
GENERATORS = {
    "vision_service.smoke.sample": smoke.sample,
    synthetic.ENTRYPOINT: synthetic.generate,
}


@pytest.fixture
def catalog(tmp_path: Path) -> Path:
    target = tmp_path / "datasets"
    shutil.copytree(ROOT, target)
    return target


def record_path(root: Path, dataset_id: str, version: int) -> Path:
    return root / "versions" / dataset_id / f"{version}.json"


def read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def pin(root: Path, key: str, path: Path) -> None:
    index = read(root / "index.json")
    index["versions"][key] = record_digest(path)
    write(root / "index.json", index)


def public_version(root: Path, sources: list[str], licence: list[str]) -> Path:
    """A PUBLIC version derived from the committed synthetic record's shape."""
    value = read(record_path(root, "vision-smoke-synthetic", 1))
    value.update(
        dataset_id="public-candidate",
        provenance_class="PUBLIC",
        source_datasets=sources,
        licence=licence,
        label_provenance="EXTERNAL",
        generator=None,
        data_location="SeaweedFS dataset bucket (not yet imported)",
    )
    path = record_path(root, "public-candidate", 1)
    write(path, value)
    pin(root, "public-candidate@1", path)
    return path


# --- committed catalog -------------------------------------------------------


def test_committed_catalog_loads_with_pinned_records() -> None:
    register, versions = load_catalog(ROOT)
    assert set(versions) == {SYNTHETIC, SV, KSDD2}
    item = versions[SYNTHETIC]
    assert item.provenance_class == "SYNTHETIC" and item.source_datasets == ()
    assert item.class_distribution == {"defect": 4, "no_defect": 4}
    assert core_dependency_admissible(item, register)


@pytest.mark.parametrize("key", [SYNTHETIC, SV])
def test_synthetic_version_regenerates_to_its_content_hash(key: str) -> None:
    _, versions = load_catalog(ROOT)
    item = versions[key]
    assert regenerate(item, GENERATORS) == item.content_hash


def test_kolektorsdd2_version_is_public_licence_verified_and_complete() -> None:
    """WP-VDATA-002: the imported public set matches the upstream counts."""
    register, versions = load_catalog(ROOT)
    item = versions[KSDD2]
    assert item.provenance_class == "PUBLIC" and item.source_datasets == (
        "kolektorsdd2",
    )
    assert item.licence == ("CC-BY-NC-SA-4.0",) and item.label_provenance == "EXTERNAL"
    assert item.class_distribution == {"defect": 356, "no_defect": 2979}
    upstream = Counter(s["name"].split("/")[0] for s in item.samples)
    assert upstream == {"train": 2331, "test": 1004}
    assert core_dependency_admissible(item, register)


def test_sv_version_covers_every_scenario_family() -> None:
    """WP-VDATA-003: the published SV set has every family, OOD included."""
    register, versions = load_catalog(ROOT)
    item = versions[SV]
    assert set(item.class_distribution) == set(synthetic.FAMILIES)
    assert item.generator is not None
    assert item.generator["version"] == synthetic.GENERATOR_VERSION
    assert core_dependency_admissible(item, register)


def test_register_records_rights_without_guessing() -> None:
    register = load_register(ROOT / "rights-register.json")
    verified = {k for k, v in register.items() if v.licence_status == "VERIFIED"}
    assert verified == {"mvtec-ad", "kolektorsdd2"}
    for entry in register.values():
        assert entry.core_dependency_allowed == (entry.licence_status == "VERIFIED")
        if entry.licence_status != "VERIFIED":
            assert entry.licence is None
    assert register["magnetic-tile"].licence_status == "NO_EXPLICIT_LICENCE"
    assert register["gdxray"].licence_status == "UNVERIFIED"


def test_cards_exist_for_every_version() -> None:
    _, versions = load_catalog(ROOT)
    for item in versions.values():
        card = ROOT / "cards" / f"{item.dataset_id}-v{item.version}.md"
        assert item.content_hash in card.read_text(encoding="utf-8")


# --- immutability and reference integrity ------------------------------------


def test_editing_a_published_version_is_rejected(catalog: Path) -> None:
    path = record_path(catalog, "vision-smoke-synthetic", 1)
    value = read(path)
    value["creator"] = "someone else"
    write(path, value)
    with pytest.raises(DatasetGovernanceError, match="pinned digest"):
        load_catalog(catalog)


def test_unpinned_or_missing_versions_are_rejected(catalog: Path) -> None:
    index = read(catalog / "index.json")
    index["versions"]["vision-smoke-synthetic@2"] = "0" * 64
    write(catalog / "index.json", index)
    with pytest.raises(DatasetGovernanceError, match="pinned and present"):
        load_catalog(catalog)


def test_correction_is_a_new_version_with_a_resolving_parent(catalog: Path) -> None:
    value = read(record_path(catalog, "vision-smoke-synthetic", 1))
    value.update(version=2, parent_version=1)
    path = record_path(catalog, "vision-smoke-synthetic", 2)
    write(path, value)
    pin(catalog, "vision-smoke-synthetic@2", path)
    _, versions = load_catalog(catalog)
    assert versions["vision-smoke-synthetic@2"].parent_version == 1

    value.update(version=3, parent_version=2)
    orphan = record_path(catalog, "vision-smoke-synthetic", 3)
    write(orphan, value)
    pin(catalog, "vision-smoke-synthetic@3", orphan)
    path.unlink()
    index = read(catalog / "index.json")
    del index["versions"]["vision-smoke-synthetic@2"]
    write(catalog / "index.json", index)
    with pytest.raises(DatasetGovernanceError, match="parent_version"):
        load_catalog(catalog)


def test_unknown_source_is_rejected(catalog: Path) -> None:
    public_version(catalog, ["not-registered"], ["CC-BY-NC-SA-4.0"])
    with pytest.raises(DatasetGovernanceError, match="rights register"):
        load_catalog(catalog)


def test_licence_must_match_the_register(catalog: Path) -> None:
    public_version(catalog, ["mvtec-ad"], ["MIT"])
    with pytest.raises(DatasetGovernanceError, match="licence"):
        load_catalog(catalog)


# --- rights and core-dependency admission ------------------------------------


@pytest.mark.parametrize(
    ("source", "licence", "admissible"),
    [
        ("mvtec-ad", "CC-BY-NC-SA-4.0", True),
        ("neu-surface-defect", "NO_EXPLICIT_LICENCE", False),
        ("magnetic-tile", "NO_EXPLICIT_LICENCE", False),
        ("gdxray", "UNVERIFIED", False),
    ],
)
def test_only_verified_rights_back_a_core_dependency(
    catalog: Path, source: str, licence: str, admissible: bool
) -> None:
    public_version(catalog, [source], [licence])
    register, versions = load_catalog(catalog)
    item = versions["public-candidate@1"]
    assert core_dependency_admissible(item, register) is admissible
    if not admissible:
        with pytest.raises(DatasetGovernanceError, match="core dependency"):
            require_core_admissible(item, register)


def test_oracle_derived_labels_are_never_core_admissible(catalog: Path) -> None:
    path = public_version(catalog, ["mvtec-ad"], ["CC-BY-NC-SA-4.0"])
    value = read(path)
    value["label_provenance"] = "ORACLE_DERIVED"
    write(path, value)
    pin(catalog, "public-candidate@1", path)
    register, versions = load_catalog(catalog)
    assert not core_dependency_admissible(versions["public-candidate@1"], register)


# --- record-level negative paths ---------------------------------------------


def mutate(catalog: Path, change: Any) -> Path:
    path = record_path(catalog, "vision-smoke-synthetic", 1)
    value = copy.deepcopy(read(path))
    change(value)
    write(path, value)
    return path


@pytest.mark.parametrize(
    ("change", "match"),
    [
        (lambda v: v.update(dataset_id="https://example.org/data"), "URL"),
        (lambda v: v.update(data_location="s3://bucket/latest"), "URL"),
        (lambda v: v.update(version=2), "file location"),
        (lambda v: v.update(provenance_class="REAL_FACTORY"), "provenance_class"),
        (lambda v: v.update(source_datasets=["mvtec-ad"]), "SYNTHETIC"),
        (lambda v: v.update(generator=None), "generator"),
        (lambda v: v.update(label_provenance="EXTERNAL"), "SYNTHETIC"),
        (lambda v: v.update(licence=["CC-BY-4.0"]), "project-owned"),
        (lambda v: v.update(sample_count=9), "sample_count"),
        (lambda v: v["class_distribution"].update(defect=5), "class_distribution"),
        (lambda v: v.update(content_hash="0" * 64), "content_hash"),
        (lambda v: v["samples"].append(dict(v["samples"][0])), "duplicate"),
        (lambda v: v.update(source_commit="main"), "source_commit"),
        (lambda v: v.update(parent_version=1), "parent_version"),
        (lambda v: v.pop("licence"), "fields"),
    ],
)
def test_invalid_records_are_rejected(catalog: Path, change: Any, match: str) -> None:
    path = mutate(catalog, change)
    register = load_register(catalog / "rights-register.json")
    with pytest.raises(DatasetGovernanceError, match=match):
        load_version(path, register)


def test_unverified_source_cannot_name_a_licence(catalog: Path) -> None:
    path = catalog / "rights-register.json"
    value = read(path)
    for entry in value["sources"]:
        if entry["source_id"] == "neu-surface-defect":
            entry["licence"] = "MIT"
    write(path, value)
    with pytest.raises(DatasetGovernanceError, match="VERIFIED"):
        load_register(path)


def test_content_hash_is_order_independent() -> None:
    _, versions = load_catalog(ROOT)
    samples = versions[SYNTHETIC].samples
    assert content_hash(tuple(reversed(samples))) == content_hash(samples)


def test_errors_never_echo_values(catalog: Path) -> None:
    path = mutate(catalog, lambda v: v.update(dataset_id="SECRET-PATH-VALUE"))
    register = load_register(catalog / "rights-register.json")
    with pytest.raises(DatasetGovernanceError) as raised:
        load_version(path, register)
    assert "SECRET" not in str(raised.value)


# --- catalog health surface (NFR-DATA-006) -----------------------------------


def test_catalog_report_measures_provenance_coverage() -> None:
    from vision_service.datasets import catalog_report

    report = catalog_report(ROOT)
    assert report["status"] == "OK"
    assert report["provenance_identified_percent"] == 100.0
    assert report["core_admissible_versions"] == [KSDD2, SYNTHETIC, SV]
    assert report["core_dependency_allowed_sources"] == ["kolektorsdd2", "mvtec-ad"]
    assert sum(report["rights_by_status"].values()) == report["rights_register_sources"]


def test_catalog_report_fails_visibly_without_echoing_values(catalog: Path) -> None:
    from vision_service.datasets import catalog_report, main

    mutate(catalog, lambda v: v.update(creator="SECRET-OWNER"))
    report = catalog_report(catalog)
    assert report["status"] == "FAILED" and "pinned digest" in report["error"]
    assert "SECRET" not in json.dumps(report)
    assert main([str(catalog)]) == 1
    assert main([str(ROOT)]) == 0
