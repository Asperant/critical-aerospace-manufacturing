from __future__ import annotations

import csv
import hashlib
import sys
from pathlib import Path

import h5py
import numpy as np
import pytest
from ai_intelligence.predictive.dataset import M1TargetKind, Partition

_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import m1_milling_dataset as milling_dataset  # noqa: E402
from m1_milling_dataset import (  # noqa: E402
    SOURCE_ARCHIVE_SHA256,
    MillingDatasetError,
    build_stiehl_m1_dataset,
    verify_source_archive,
)


def _write_fixture(root: Path) -> None:
    rows: list[dict[str, object]] = []
    root.mkdir(parents=True, exist_ok=True)
    for machine in range(1, 4):
        for tool in range((machine - 1) * 3 + 1, machine * 3 + 1):
            trajectory = ((0, 0), (1000, 50), (2000, 150), (4000, 170))
            if tool == 2:
                trajectory = ((0, 0), (20, 150), (2000, 170), (4000, 180))
            for run, (contact, wear) in enumerate(trajectory, start=1):
                filename = f"M{machine}T{tool}R{run}C{contact}VB{wear}.h5"
                rows.append(
                    {
                        "filename": filename,
                        "machine": machine,
                        "tool": tool,
                        "run": run,
                        "cumulated_tool_contact_time": contact,
                        "wear": wear,
                    }
                )
                with h5py.File(root / filename, "w") as target:
                    labels = target.create_group("labels")
                    for name, value in (
                        ("machine", machine),
                        ("tool", tool),
                        ("run", run),
                        ("cumulated_tool_contact_time", contact),
                        ("wear", wear),
                    ):
                        labels.create_dataset(name, data=np.array([value]))
                    sensor = target.create_group("signals_sensor")
                    sensor.create_dataset("time_sensor", data=np.array([0.0, 1.0]))
                    for axis, offset in zip(
                        ("x", "y", "z"), (1.0, 2.0, 3.0), strict=True
                    ):
                        sensor.create_dataset(
                            f"force_sensor_{axis}",
                            data=np.array([offset + run, offset + run + 2]),
                        )
    with (root / "filelist.csv").open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_builder_freezes_whole_tools_and_excludes_wear_from_features(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_fixture(tmp_path)
    monkeypatch.setattr(
        milling_dataset,
        "SOURCE_FILELIST_SHA256",
        hashlib.sha256((tmp_path / "filelist.csv").read_bytes()).hexdigest(),
    )

    dataset = build_stiehl_m1_dataset(tmp_path, SOURCE_ARCHIVE_SHA256)

    assert dataset.split_manifest.assignments == {
        f"10.17632/zpxs87bjt8.3:machine-{machine}:tool-{tool}": partition
        for machine in range(1, 4)
        for tool, partition in zip(
            range((machine - 1) * 3 + 1, machine * 3 + 1),
            (Partition.TRAIN, Partition.VALIDATION, Partition.TEST),
            strict=True,
        )
    }
    assert dataset.split_manifest.frozen
    assert len(dataset.examples) == 17
    assert all(
        target.kind is M1TargetKind.DEGRADATION_EVENT_WITHIN_HORIZON
        for target in dataset.targets
    )
    for example in dataset.examples:
        assert all("wear" not in name for name in example.features)
        assert all(
            feature.observed_at <= example.feature_cutoff_time
            for feature in example.features.values()
        )
        assert example.split_group_id in dataset.split_manifest.assignments
    negative = next(
        example for example in dataset.examples if "M1T1R1" in example.sample_id
    )
    positive = next(
        example for example in dataset.examples if "M1T2R1" in example.sample_id
    )
    assert [outcome.value for outcome in negative.outcomes.values()] == [
        False,
        False,
        False,
    ]
    positive_outcomes = list(positive.outcomes.values())
    assert [outcome.value for outcome in positive_outcomes] == [True, True, True]
    assert positive_outcomes[0].event_time is not None


def test_builder_rejects_unpinned_digest_and_csv_hdf5_disagreement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_fixture(tmp_path)
    monkeypatch.setattr(
        milling_dataset,
        "SOURCE_FILELIST_SHA256",
        hashlib.sha256((tmp_path / "filelist.csv").read_bytes()).hexdigest(),
    )
    with pytest.raises(MillingDatasetError, match="digest"):
        build_stiehl_m1_dataset(tmp_path, "0" * 64)

    with h5py.File(tmp_path / "M1T1R1C0VB0.h5", "r+") as source:
        source["labels/wear"][...] = np.array([1.0])
    with pytest.raises(MillingDatasetError, match="disagree"):
        build_stiehl_m1_dataset(tmp_path, SOURCE_ARCHIVE_SHA256)


def test_archive_verifier_checks_exact_published_bytes(tmp_path: Path) -> None:
    archive = tmp_path / "source.zip"
    archive.write_bytes(b"not the published archive")

    with pytest.raises(MillingDatasetError, match="SHA-256"):
        verify_source_archive(archive)
