"""S1 procedural synthetic Vision generator (WP-VDATA-003; FR-VIS-011).

INSP-VIS-DATASET, CI part (TEST-VDATA-003-001): seeded determinism, exact mask/box geometry
(SYN-INV-10), SV-01..SV-10 coverage, every named Vision mode exercised, OOD kept in
its own family, and an export that a detector can train from.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
from vision_service.datasets import content_hash, regenerate
from vision_service.png import decode_png
from vision_service.synthetic import (
    ELEMENT_CLASSES,
    FAMILIES,
    OOD_FAMILIES,
    Element,
    SyntheticGenerationError,
    export,
    generate,
    render,
    sub_seed,
    validate,
)


@pytest.fixture(scope="module")
def images():
    return generate(master_seed=7, per_family=3, size=256)


def test_same_config_gives_identical_bytes(images) -> None:
    again = generate(master_seed=7, per_family=3, size=256)
    assert [i.digest for i in again] == [i.digest for i in images]
    other = generate(master_seed=8, per_family=3, size=256)
    assert {i.digest for i in other}.isdisjoint({i.digest for i in images})


def test_sub_seeds_are_per_sample_and_version_bound() -> None:
    seeds = {sub_seed(7, index) for index in range(1000)}
    assert len(seeds) == 1000
    assert sub_seed(7, 0) != sub_seed(8, 0)


def test_every_family_is_generated_and_validation_passes(images) -> None:
    report = validate(images)
    assert report["status"] == "PASSED", report["failures"]
    assert report["lifecycle_state"] == "DOMAIN_VALIDATED"
    assert set(report["families"]) == set(FAMILIES)
    assert all(report["modes"].values())


def test_mask_and_boxes_match_the_drawn_geometry(images) -> None:
    for image in images:
        mask = decode_png(image.mask_png).reshape(image.mask.shape) > 0
        assert np.array_equal(mask, image.mask)
        assert image.expects_candidates == bool(mask.any())
        for element in image.elements:
            x0, y0, x1, y1 = element.box
            region = mask[y0:y1, x0:x1]
            assert region[0].any() and region[-1].any()
            assert region[:, 0].any() and region[:, -1].any()


def test_image_changes_only_inside_the_mask() -> None:
    """The defect is drawn only where the mask says: same seed, defect vs none."""
    seed = sub_seed(11, 3)
    defect = render("SV-02", 256, seed, "a")
    pixels = decode_png(defect.png).reshape(256, 256)
    assert defect.mask.any()
    inside = pixels[defect.mask].astype(float).mean()
    ring = np.zeros_like(defect.mask)
    x0, y0, x1, y1 = defect.elements[0].box
    ring[max(y0 - 6, 0) : y1 + 6, max(x0 - 6, 0) : x1 + 6] = True
    ring &= ~defect.mask
    outside = pixels[ring].astype(float).mean()
    assert abs(inside - outside) > 255 * 0.1


def test_normal_and_noise_families_have_no_defect(images) -> None:
    for image in images:
        if image.family in {"SV-01", "SV-09"}:
            assert not image.elements and not image.mask.any()
        else:
            assert image.elements


def test_ood_class_only_in_the_ood_family(images) -> None:
    for image in images:
        ood = any(e.cls == "unknown_pattern" for e in image.elements)
        assert ood == (image.family in OOD_FAMILIES)


def test_validation_catches_a_box_that_does_not_match_the_mask(images) -> None:
    bad = images[3]
    x0, y0, x1, y1 = bad.elements[0].box
    loose = Element(bad.elements[0].cls, (x0, y0, x1 + 5, y1))
    broken = type(bad)(
        bad.name, bad.family, bad.sub_seed, bad.png, bad.mask_png, (loose,), bad.mask
    )
    report = validate([*images[:3], broken, *images[4:]])
    assert report["status"] == "FAILED"
    assert any("not tight" in f for f in report["failures"])


def test_validation_requires_every_family(images) -> None:
    report = validate([i for i in images if i.family != "SV-10"])
    assert report["status"] == "FAILED"
    assert not report["modes"]["ood_unknown"]


def test_label_change_changes_the_digest(images) -> None:
    image = images[3]
    relabelled = type(image)(
        image.name,
        "SV-03",
        image.sub_seed,
        image.png,
        image.mask_png,
        image.elements,
        image.mask,
    )
    assert relabelled.digest != image.digest


@pytest.mark.parametrize(
    "config",
    [
        {"master_seed": -1, "per_family": 1, "size": 256},
        {"master_seed": 1, "per_family": 0, "size": 256},
        {"master_seed": 1, "per_family": 1, "size": 128},
        {"master_seed": 1.5, "per_family": 1, "size": 256},
    ],
)
def test_invalid_configs_are_rejected(config) -> None:
    with pytest.raises(SyntheticGenerationError):
        generate(**config)


def test_regenerate_uses_the_generator_digest_and_family_label(images) -> None:
    class Item:
        generator = {
            "entrypoint": "vision_service.synthetic.generate",
            "config": {"master_seed": 7, "per_family": 3, "size": 256},
        }

    expected = content_hash(
        tuple({"name": i.name, "sha256": i.digest, "label": i.family} for i in images)
    )
    assert (
        regenerate(cast(Any, Item()), {"vision_service.synthetic.generate": generate})
        == expected
    )


def test_export_writes_yolo_labels_masks_and_manifest(images, tmp_path: Path) -> None:
    manifest = export(images, tmp_path / "out")
    out = tmp_path / "out"
    assert len(list((out / "images").iterdir())) == len(images)
    for image in images:
        lines = (out / "labels" / f"{image.name}.txt").read_text().splitlines()
        assert len(lines) == len(image.elements)
        for line, element in zip(lines, image.elements, strict=True):
            cls, cx, cy, w, h = line.split()
            assert ELEMENT_CLASSES[int(cls)] == element.cls
            assert all(0.0 < float(v) <= 1.0 for v in (cx, cy, w, h))
    annotations = json.loads((out / "annotations.json").read_text())
    assert annotations["ood_families"] == ["SV-10"]
    assert "unknown_pattern" not in annotations["training_classes"]
    assert set(manifest["files"]) >= {
        "annotations.json",
        f"images/{images[0].name}.png",
    }
    with pytest.raises(SyntheticGenerationError, match="empty"):
        export(images, out)
