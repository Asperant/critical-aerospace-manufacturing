"""Vision ModelPackage lineage (WP-VIS-002; FR-VIS-002, FR-VIS-003).

TEST-VIS-PIPELINE support, CI part (TEST-VIS-002-001): every committed ModelPackage
closes its chain DatasetVersion -> sealed SplitManifest -> evaluation/parity reports
for the same ONNX artifact; each broken link is rejected.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from vision_service.model_packages import ModelPackageError, load_package, load_packages

REPO = Path(__file__).resolve().parents[3]
DETECTOR = "vision-ksdd2-defect-detector"
PACKAGES = {
    "vision-ksdd2-defect-classifier@1.0.0",
    "vision-ksdd2-defect-classifier@1.1.0",
    "vision-ksdd2-defect-detector@1.0.0",
    "vision-ksdd2-defect-detector@1.1.0",
    "vision-sv-defect-detector@1.0.0",
    "vision-sv-defect-detector@1.1.0",
    "vision-ksdd2-defect-segmenter@1.0.0",
    "vision-ksdd2-defect-segmenter@1.1.0",
    "vision-ksdd2-anomaly-patchcore@1.0.0",
    "vision-sv-ood-knn@1.0.0",
}


def test_committed_packages_close_their_lineage() -> None:
    packages = load_packages(REPO)
    assert set(packages) == PACKAGES
    for record in packages.values():
        assert record["promoted"] is False
        if record["model_family"].startswith("Ultralytics"):
            assert record["licences"]["model_code_licence"].startswith("AGPL-3.0")
        if record["task"] == "anomaly_detection":
            # FR-VIS-005: fitted on defect-free TRAIN images, no classifier input.
            assert "defect-free" in record["lineage"]["training_partitions"]
        if record["task"] == "ood_detection":
            # FR-VIS-006: the unknown class is held out of the memory bank.
            assert "SV-10 excluded" in record["lineage"]["training_partitions"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for rel in (
        "services/vision-service/datasets",
        "services/vision-service/model-packages",
        "evidence/WP-VIS-002",
        "evidence/WP-VIS-003",
        "evidence/WP-VIS-004",
        "evidence/WP-VDATA-004",
    ):
        shutil.copytree(REPO / rel, tmp_path / rel)
    return tmp_path


def package_path(repo: Path) -> Path:
    return (
        repo
        / "services/vision-service/model-packages"
        / DETECTOR
        / "1.0.0"
        / "package.json"
    )


def edit(repo: Path, change: Callable[[dict[str, Any]], None]) -> Path:
    path = package_path(repo)
    record = json.loads(path.read_text())
    change(record)
    path.write_text(json.dumps(record))
    return path


def test_copy_loads(repo: Path) -> None:
    assert load_package(package_path(repo), repo)["package_id"] == DETECTOR


@pytest.mark.parametrize(
    ("change", "match"),
    [
        (lambda r: r.update(promoted=True), "promoted"),
        (lambda r: r.update(version="1.0.1"), "file location"),
        (
            lambda r: r["lineage"].update(dataset_versions=["kolektorsdd2@9"]),
            "not pinned",
        ),
        (
            lambda r: r["lineage"].update(split_manifest="kolektorsdd2-official@9"),
            "sealed",
        ),
        (
            lambda r: r["lineage"].update(final_test_digest="0" * 64),
            "final_test_digest",
        ),
        (
            lambda r: r["licences"].update(training_dataset_license_refs=["CC-BY-4.0"]),
            "licence",
        ),
        (lambda r: r["artifact"].update(sha256="0" * 64), "not for this artifact"),
        (lambda r: r["evaluation"].update(sha256="0" * 64), "pinned sha256"),
        (lambda r: r.update(task="tracking"), "task"),
        (lambda r: r.update(task="anomaly_detection"), "anomaly"),
        (lambda r: r.update(task="ood_detection"), "ood"),
        (lambda r: r.pop("parity"), "fields"),
    ],
)
def test_broken_links_are_rejected(
    repo: Path, change: Callable[[dict[str, Any]], None], match: str
) -> None:
    path = edit(repo, change)
    with pytest.raises(ModelPackageError, match=match):
        load_package(path, repo)


def test_failed_parity_is_rejected(repo: Path) -> None:
    import hashlib

    parity = repo / "evidence/WP-VIS-002/parity/ksdd2-detect.json"
    data = json.loads(parity.read_text())
    data["verdict"] = "FAIL"
    parity.write_text(json.dumps(data))
    digest = hashlib.sha256(parity.read_bytes()).hexdigest()
    path = edit(repo, lambda r: r["parity"].update(sha256=digest))
    with pytest.raises(ModelPackageError, match="parity"):
        load_package(path, repo)
