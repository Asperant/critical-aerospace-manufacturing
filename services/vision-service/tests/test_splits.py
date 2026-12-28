"""Vision SplitManifests and leakage protection (WP-VDATA-002; FR-VIS-012, NFR-DATA-002).

TEST-DATA-SPLITLEAK / INSP-VIS-DATASET, CI part (TEST-VDATA-002-001): group-level
assignment, every prohibited overlap detected, FINAL_TEST access guard, sealing and
pinning, and the KolektorSDD2 import rules on a fixture archive.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from vision_service.datasets import DatasetVersion, load_catalog, record_digest
from vision_service.public_import import PublicImportError, kolektorsdd2_samples
from vision_service.smoke import encode_gray_png
from vision_service.splits import (
    Assignment,
    FinalPartitionAccessError,
    SplitGovernanceError,
    build_assignments,
    detect_leakage,
    dump_manifest,
    final_test_digest,
    load_splits,
    require_no_final,
    samples_for,
)

ROOT = Path(__file__).resolve().parents[1] / "datasets"
SV = "vision-synthetic-sv@1"
COMMIT = "0" * 40


def policy(**change: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "strategy": "GROUP_HASH",
        "group_unit": "image",
        "seed": 1,
        "fractions": {"CALIBRATION": 0.15, "FINAL_TEST": 0.15},
        "upstream_final": None,
        "train_excluded_labels": ["SV-10"],
        "rationale": "test",
    }
    value.update(change)
    return value


@pytest.fixture(scope="module")
def sv() -> DatasetVersion:
    return load_catalog(ROOT)[1][SV]


def codes(
    assignments: list[Assignment], version: DatasetVersion, **kw: Any
) -> set[str]:
    return {f.code for f in detect_leakage(assignments, version, **kw)}


# --- building -------------------------------------------------------------------


def test_build_is_deterministic_group_level_and_leak_free(sv: DatasetVersion) -> None:
    first = build_assignments(sv, policy())
    assert first == build_assignments(sv, policy())
    assert build_assignments(sv, policy(seed=2)) != first
    assert not detect_leakage(first, sv, train_excluded_labels=["SV-10"])
    shares = {
        p: sum(a.partition == p for a in first) / len(first)
        for p in ("TRAIN", "FINAL_TEST")
    }
    assert 0.55 < shares["TRAIN"] < 0.8 and 0.08 < shares["FINAL_TEST"] < 0.25


def test_excluded_ood_family_never_enters_train(sv: DatasetVersion) -> None:
    labels = {s["name"]: s["label"] for s in sv.samples}
    built = build_assignments(sv, policy())
    ood = [a for a in built if labels[a.sample] == "SV-10"]
    assert ood and all(a.partition in {"CALIBRATION", "FINAL_TEST"} for a in ood)


def test_upstream_official_final_is_preserved(sv: DatasetVersion) -> None:
    renamed = DatasetVersion(
        **{
            **sv.__dict__,
            "samples": tuple(
                {**s, "name": ("test/" if i % 4 == 0 else "train/") + s["name"]}
                for i, s in enumerate(sv.samples)
            ),
        }
    )
    built = build_assignments(
        renamed,
        policy(
            strategy="UPSTREAM_OFFICIAL_THEN_GROUP_HASH",
            upstream_final="test",
            fractions={"CALIBRATION": 0.15},
            train_excluded_labels=[],
        ),
    )
    for a in built:
        assert (a.partition == "FINAL_TEST") == a.sample.startswith("test/")


@pytest.mark.parametrize(
    "change",
    [
        {"strategy": "RANDOM_ROW"},
        {"fractions": {"CALIBRATION": 0.6, "FINAL_TEST": 0.5}},
        {"fractions": {"VALIDATION": 0.1}},
        {"upstream_final": "test"},
        {"seed": "1"},
        {"group_unit": "lot"},
    ],
)
def test_invalid_policies_are_rejected(
    sv: DatasetVersion, change: dict[str, Any]
) -> None:
    with pytest.raises(SplitGovernanceError):
        build_assignments(sv, policy(**change))


# --- leakage detector -------------------------------------------------------------


Mutation = Callable[[list[Assignment]], list[Assignment]]


def _move_group_member(a: list[Assignment]) -> list[Assignment]:
    first = a[0]
    other = next(x for x in a if x.partition != first.partition)
    return [*a[:-1], Assignment(other.sample, first.group, other.partition)]


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (
            lambda a: [
                *a,
                Assignment(
                    a[0].sample,
                    a[0].group,
                    "FINAL_TEST" if a[0].partition != "FINAL_TEST" else "TRAIN",
                ),
            ],
            "SAMPLE_OVERLAP",
        ),
        (lambda a: [*a, a[0]], "SAMPLE_ASSIGNED_TWICE"),
        (
            lambda a: [Assignment(x.sample, "g", x.partition) for x in a],
            "GROUP_OVERLAP",
        ),
        (lambda a: a[1:], "UNASSIGNED_SAMPLE"),
        (lambda a: [*a, Assignment("nope", "nope", "TRAIN")], "UNKNOWN_SAMPLE"),
        (
            lambda a: [Assignment(a[0].sample, a[0].group, "VALIDATION"), *a[1:]],
            "PARTITION_INVALID",
        ),
    ],
)
def test_detector_finds_each_prohibited_overlap(
    sv: DatasetVersion, mutate: Mutation, code: str
) -> None:
    built = list(build_assignments(sv, policy()))
    assert code in codes(mutate(built), sv)


def test_detector_finds_ood_in_train(sv: DatasetVersion) -> None:
    labels = {s["name"]: s["label"] for s in sv.samples}
    built = [
        Assignment(a.sample, a.group, "TRAIN") if labels[a.sample] == "SV-10" else a
        for a in build_assignments(sv, policy())
    ]
    assert "EXCLUDED_LABEL_IN_TRAIN" in codes(
        built, sv, train_excluded_labels=["SV-10"]
    )


def test_detector_finds_identical_content_across_partitions(sv: DatasetVersion) -> None:
    built = build_assignments(sv, policy())
    a = next(x for x in built if x.partition == "TRAIN")
    b = next(x for x in built if x.partition == "FINAL_TEST")
    copied = DatasetVersion(
        **{
            **sv.__dict__,
            "samples": tuple(
                {
                    **s,
                    "sha256": next(
                        t["sha256"] for t in sv.samples if t["name"] == a.sample
                    ),
                }
                if s["name"] == b.sample
                else s
                for s in sv.samples
            ),
        }
    )
    assert "DUPLICATE_CONTENT_ACROSS_PARTITIONS" in codes(list(built), copied)


def test_excluded_samples_must_be_known_and_unassigned(sv: DatasetVersion) -> None:
    built = list(build_assignments(sv, policy()))
    assert "EXCLUDED_AND_ASSIGNED" in codes(
        built, sv, excluded=[{"sample": built[0].sample, "reason": "x"}]
    )
    assert not codes(
        built[1:], sv, excluded=[{"sample": built[0].sample, "reason": "x"}]
    )


# --- committed manifests, sealing, pinning -------------------------------------------


@pytest.fixture
def catalog(tmp_path: Path, sv: DatasetVersion) -> Path:
    target = tmp_path / "datasets"
    shutil.copytree(ROOT, target)
    splits = target / "splits"
    if splits.exists():
        shutil.rmtree(splits)
    built = build_assignments(sv, policy())
    record = {
        "schema": "vision.split-manifest/v1",
        "split_id": "sv-test",
        "version": 1,
        "dataset_version": SV,
        "policy": policy(),
        "excluded": [],
        "sealed": True,
        "final_test_digest": final_test_digest(built, sv),
        "creator": "test",
        "source_commit": COMMIT,
        "assignments": [[a.sample, a.group, a.partition] for a in built],
    }
    write_manifest(target, record)
    return target


def write_manifest(root: Path, record: dict[str, Any]) -> Path:
    path = root / "splits" / record["split_id"] / f"{record['version']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_manifest(record), encoding="utf-8")
    index = {"schema": "vision.split-manifest-index/v1", "manifests": {}}
    index_path = root / "splits" / "index.json"
    if index_path.exists():
        index = json.loads(index_path.read_text())
    index["manifests"][f"{record['split_id']}@{record['version']}"] = record_digest(
        path
    )
    index_path.write_text(json.dumps(index, indent=2) + "\n")
    return path


def test_committed_style_manifest_loads(catalog: Path) -> None:
    split = load_splits(catalog)["sv-test@1"]
    assert split.sealed and split.dataset_version == SV
    assert set(split.members("TRAIN")).isdisjoint(split.members("FINAL_TEST"))


def test_editing_a_pinned_manifest_is_rejected(catalog: Path) -> None:
    path = catalog / "splits" / "sv-test" / "1.json"
    path.write_text(path.read_text().replace('"creator": "test"', '"creator": "other"'))
    with pytest.raises(SplitGovernanceError, match="pinned digest"):
        load_splits(catalog)


def test_moving_a_final_sample_breaks_the_seal(catalog: Path) -> None:
    path = catalog / "splits" / "sv-test" / "1.json"
    record = json.loads(path.read_text())
    entry = next(e for e in record["assignments"] if e[2] == "FINAL_TEST")
    entry[2] = "CALIBRATION"
    write_manifest(catalog, record)
    with pytest.raises(SplitGovernanceError, match="final_test_digest"):
        load_splits(catalog)


def test_leaking_manifest_is_rejected_on_load(catalog: Path) -> None:
    path = catalog / "splits" / "sv-test" / "1.json"
    record = json.loads(path.read_text())
    record["assignments"].append(list(record["assignments"][0][:2]) + ["FINAL_TEST"])
    write_manifest(catalog, record)
    with pytest.raises(SplitGovernanceError, match="leaks"):
        load_splits(catalog)


def test_manifest_for_an_unpinned_dataset_is_rejected(catalog: Path) -> None:
    path = catalog / "splits" / "sv-test" / "1.json"
    record = json.loads(path.read_text())
    record["dataset_version"] = "vision-synthetic-sv@9"
    write_manifest(catalog, record)
    with pytest.raises(SplitGovernanceError, match="dataset_version"):
        load_splits(catalog)


# --- access guard -------------------------------------------------------------------


def test_training_can_never_read_final(catalog: Path) -> None:
    split = load_splits(catalog)["sv-test@1"]
    assert samples_for(split, "TRAINING", "TRAIN")
    for purpose in ("TRAINING", "CALIBRATION", "MODEL_SELECTION"):
        with pytest.raises(FinalPartitionAccessError):
            samples_for(split, purpose, "FINAL_TEST")
    with pytest.raises(FinalPartitionAccessError):
        samples_for(split, "FINAL_EVALUATION", "TRAIN")
    assert samples_for(split, "FINAL_EVALUATION", "FINAL_TEST")
    with pytest.raises(FinalPartitionAccessError):
        require_no_final(
            split, [*split.members("TRAIN"), split.members("FINAL_TEST")[0]]
        )
    require_no_final(split, split.members("TRAIN"))


def test_unsealed_final_is_not_readable(catalog: Path, sv: DatasetVersion) -> None:
    path = catalog / "splits" / "sv-test" / "1.json"
    record = json.loads(path.read_text())
    record.update(sealed=False, final_test_digest=None)
    write_manifest(catalog, record)
    split = load_splits(catalog)["sv-test@1"]
    with pytest.raises(FinalPartitionAccessError, match="sealed"):
        samples_for(split, "FINAL_EVALUATION", "FINAL_TEST")


# --- KolektorSDD2 import ---------------------------------------------------------------


def _png(value: float, mark: bool = False) -> bytes:
    image = np.full((8, 8), value)
    if mark:
        image[2:4, 2:4] = 1.0
    return encode_gray_png(image)


def ksdd2(tmp_path: Path) -> Path:
    root = tmp_path / "ksdd2"
    for split, ids in (("train", (1, 2, 3)), ("test", (7,))):
        (root / split).mkdir(parents=True)
        for i in ids:
            (root / split / f"{i}.png").write_bytes(_png(0.1 * i))
            (root / split / f"{i}_GT.png").write_bytes(_png(0.0, mark=i == 2))
    (root / "split_weakly_0.pyb").write_bytes(b"\x80\x04not-read")
    return root


def test_kolektorsdd2_import_labels_from_masks(tmp_path: Path) -> None:
    result = kolektorsdd2_samples(ksdd2(tmp_path))
    labels = {s["name"]: s["label"] for s in result.samples}
    assert labels == {
        "train/1": "no_defect",
        "train/2": "defect",
        "train/3": "no_defect",
        "test/7": "no_defect",
    }


def test_kolektorsdd2_exact_copy_is_dropped_and_reported(tmp_path: Path) -> None:
    root = ksdd2(tmp_path)
    (root / "train" / "1 (copy).png").write_bytes(
        (root / "train" / "1.png").read_bytes()
    )
    (root / "train" / "1_GT (copy).png").write_bytes(
        (root / "train" / "1_GT.png").read_bytes()
    )
    result = kolektorsdd2_samples(root)
    assert result.dropped_duplicates == (("train/1 (copy)", "train/1"),)
    assert len(result.samples) == 4


def test_kolektorsdd2_rejects_a_differing_copy_and_missing_mask(tmp_path: Path) -> None:
    root = ksdd2(tmp_path)
    (root / "train" / "1 (copy).png").write_bytes(_png(0.9))
    (root / "train" / "1_GT (copy).png").write_bytes(_png(0.0))
    with pytest.raises(PublicImportError, match="copy"):
        kolektorsdd2_samples(root)
    (root / "train" / "1 (copy).png").unlink()
    (root / "train" / "3_GT.png").unlink()
    with pytest.raises(PublicImportError, match="mask"):
        kolektorsdd2_samples(root)


def test_kolektorsdd2_mask_change_changes_the_sample_hash(tmp_path: Path) -> None:
    root = ksdd2(tmp_path)
    before = {s["name"]: s["sha256"] for s in kolektorsdd2_samples(root).samples}
    (root / "train" / "1_GT.png").write_bytes(_png(0.0, mark=True))
    after = {s["name"]: s["sha256"] for s in kolektorsdd2_samples(root).samples}
    assert (
        before["train/1"] != after["train/1"] and before["train/3"] == after["train/3"]
    )


# --- committed, sealed manifests ---------------------------------------------------


def test_committed_manifests_are_sealed_leak_free_and_reproducible() -> None:
    """The frozen manifests load (zero findings), and rebuild from their policies."""
    splits = load_splits(ROOT)
    assert set(splits) == {
        "kolektorsdd2-official@1",
        "kolektorsdd2-official@2",
        "vision-synthetic-sv-split@1",
        "vision-synthetic-sv-split@2",
    }
    _, versions = load_catalog(ROOT)
    for split in splits.values():
        assert split.sealed
        version = versions[split.dataset_version]
        assert build_assignments(version, split.policy) == split.assignments


def test_committed_kolektorsdd2_final_is_the_upstream_test_split() -> None:
    split = load_splits(ROOT)["kolektorsdd2-official@1"]
    final = split.members("FINAL_TEST")
    assert len(final) == 1004 and all(name.startswith("test/") for name in final)
    assert not any(name.startswith("test/") for name in split.members("TRAIN"))


def test_committed_sv_split_keeps_ood_out_of_train() -> None:
    split = load_splits(ROOT)["vision-synthetic-sv-split@1"]
    _, versions = load_catalog(ROOT)
    labels = {s["name"]: s["label"] for s in versions[split.dataset_version].samples}
    assert "SV-10" not in {labels[n] for n in split.members("TRAIN")}


# --- DEV partition (CHG-105, WP-VDATA-005) ----------------------------------------


def test_dev_is_carved_from_train_only_and_keeps_calibration_and_final(
    sv: DatasetVersion,
) -> None:
    base = {a.sample: a.partition for a in build_assignments(sv, policy())}
    with_dev = build_assignments(
        sv, policy(fractions={"CALIBRATION": 0.15, "FINAL_TEST": 0.15, "DEV": 0.2})
    )
    moved = [a for a in with_dev if a.partition != base[a.sample]]
    assert moved and all(
        base[a.sample] == "TRAIN" and a.partition == "DEV" for a in moved
    )
    assert not codes(list(with_dev), sv, train_excluded_labels=["SV-10"])


def test_dev_share_is_taken_per_label_stratum(sv: DatasetVersion) -> None:
    built = build_assignments(
        sv, policy(fractions={"CALIBRATION": 0.15, "FINAL_TEST": 0.15, "DEV": 0.2})
    )
    labels = {s["name"]: s["label"] for s in sv.samples}
    for label in {labels[a.sample] for a in built if a.partition == "DEV"}:
        pool = [
            a
            for a in built
            if labels[a.sample] == label and a.partition in {"TRAIN", "DEV"}
        ]
        dev = sum(a.partition == "DEV" for a in pool)
        assert dev == round(0.2 * len(pool))


@pytest.mark.parametrize(
    "fractions",
    [
        {"CALIBRATION": 0.15, "DEV": 0.6},
        {"CALIBRATION": 0.15, "DEV": -0.1},
        {"CALIBRATION": 0.15, "DEV": "0.1"},
    ],
)
def test_dev_fraction_is_bounded(sv: DatasetVersion, fractions: dict[str, Any]) -> None:
    with pytest.raises(SplitGovernanceError, match="fractions"):
        build_assignments(sv, policy(fractions=fractions))


def test_committed_dev_splits_match_their_version_1() -> None:
    splits = load_splits(ROOT)
    for split_id in ("kolektorsdd2-official", "vision-synthetic-sv-split"):
        one, two = splits[f"{split_id}@1"], splits[f"{split_id}@2"]
        for part in ("CALIBRATION", "FINAL_TEST"):
            assert set(one.members(part)) == set(two.members(part))
        assert set(two.members("DEV")) <= set(one.members("TRAIN"))
        assert two.final_test_digest == one.final_test_digest
        assert samples_for(two, "MODEL_SELECTION", "DEV") == two.members("DEV")
        with pytest.raises(FinalPartitionAccessError):
            samples_for(two, "TRAINING", "DEV")
