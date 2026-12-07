"""S1 procedural synthetic Vision data generator (WP-VDATA-003; FR-VIS-011).

Team-generated images with no third-party parent content. Every sample is drawn
from one ScenarioFamily (01: SV-01..SV-10) on a randomized machined-metal surface.
Defect geometry is rasterized first; the image is changed only inside that
geometry, so the mask and the bounding boxes are exact by construction (SYN-INV-10).

Determinism: one master seed, and a per-sample sub-seed derived from the generator
version, the master seed and the sample index. The same config always yields the
same bytes, so a DatasetVersion can be verified by regenerating it.

Labels are generator truth for synthetic images (label provenance SYNTHETIC). They
describe what was drawn, not a real process root cause (SYN-INV-11). SV-10 is the
unknown/OOD family: it is labelled, but its pattern class is outside the training
taxonomy and selected splits must keep it out of training (01 items 301-303).

Run ``python -m vision_service.synthetic <record.json> <out-dir>`` to regenerate a
committed DatasetVersion, check its content hash and write images, masks, YOLO
labels and a file manifest to ``out-dir``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from vision_service.datasets import (
    DatasetGovernanceError,
    content_hash,
    load_register,
    load_version,
)
from vision_service.smoke import encode_gray_png

GENERATOR_VERSION = "vision-synthetic-sv/1"
ENTRYPOINT = "vision_service.synthetic.generate"

FAMILIES: dict[str, str] = {
    "SV-01": "normal / no defect",
    "SV-02": "single localized defect",
    "SV-03": "multiple local defects",
    "SV-04": "spatial cluster",
    "SV-05": "edge / ring-like",
    "SV-06": "line / scratch-like",
    "SV-07": "mixed pattern",
    "SV-08": "low-contrast defect",
    "SV-09": "acquisition noise (no defect)",
    "SV-10": "unknown / OOD pattern",
}
OOD_FAMILIES = frozenset({"SV-10"})
# Element classes; ids are the YOLO class ids. unknown_pattern is outside the
# training taxonomy and only exists so OOD handling can be evaluated.
ELEMENT_CLASSES = ("spot", "scratch", "ring", "unknown_pattern")
TRAINING_CLASSES = ("spot", "scratch", "ring")

# SyntheticDataSpec parameter space for this generator version. Changing any value
# is a new GENERATOR_VERSION, because it changes the produced bytes.
SPEC: dict[str, Any] = {
    "generator_version": GENERATOR_VERSION,
    "lane": "S1 independent procedural",
    "surface": {
        "base_level": [0.37, 0.53],
        "illumination_gradient": [0.0, 0.12],
        "machining_mark_amplitude": [0.0, 0.04],
        "machining_mark_period_px": [6.0, 18.0],
    },
    "domain_randomization": {
        "default": {"grain_sigma": [0.010, 0.030]},
        "acquisition_noise": {
            "grain_sigma": [0.060, 0.090],
            "row_banding": [0.02, 0.05],
            "vignetting": [0.10, 0.25],
        },
    },
    "difficulty": {
        "standard_contrast": [0.15, 0.35],
        "low_contrast": [0.03, 0.06],
    },
    "defects": {
        "spot_radius_px": [3, 10],
        "cluster_spots": [5, 9],
        "cluster_radius_frac": [0.08, 0.14],
        "multiple_spots": [2, 4],
        "scratch_length_frac": [0.25, 0.6],
        "scratch_width_px": [1.5, 3.0],
        "ring_radius_frac": [0.18, 0.4],
        "ring_width_px": [2.0, 4.0],
        "ood_square_px": [24, 48],
        "ood_cell_px": [3, 6],
        "min_gap_px": 3,
    },
}

Box = tuple[int, int, int, int]  # x0, y0, x1, y1 with exclusive x1/y1
Array = NDArray[np.float64]
Mask = NDArray[np.bool_]


class SyntheticGenerationError(ValueError):
    """A generator config or a produced sample violates the synthetic data contract."""


@dataclass(frozen=True)
class Element:
    cls: str
    box: Box


@dataclass(frozen=True)
class SyntheticImage:
    name: str
    family: str
    sub_seed: int
    png: bytes
    mask_png: bytes
    elements: tuple[Element, ...]
    mask: Mask

    @property
    def label(self) -> str:
        return self.family

    @property
    def expects_candidates(self) -> bool:
        return bool(self.elements)

    @property
    def annotation(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "family": self.family,
            "sub_seed": self.sub_seed,
            "ood": self.family in OOD_FAMILIES,
            "elements": [{"class": e.cls, "box": list(e.box)} for e in self.elements],
        }

    @property
    def digest(self) -> str:
        """SHA-256 over image, mask and annotation, so a label change is detected."""
        payload = json.dumps(self.annotation, sort_keys=True, separators=(",", ":"))
        h = hashlib.sha256()
        for part in (self.png, self.mask_png, payload.encode("utf-8")):
            h.update(hashlib.sha256(part).digest())
        return h.hexdigest()


def sub_seed(master_seed: int, index: int) -> int:
    key = f"{GENERATOR_VERSION}:{master_seed}:{index}".encode()
    return int.from_bytes(hashlib.sha256(key).digest()[:8], "big")


def _uniform(rng: np.random.Generator, bounds: Sequence[float]) -> float:
    return float(rng.uniform(bounds[0], bounds[1]))


def _randint(rng: np.random.Generator, bounds: Sequence[int]) -> int:
    return int(rng.integers(bounds[0], bounds[1] + 1))


class _Canvas:
    def __init__(self, size: int, rng: np.random.Generator) -> None:
        self.size = size
        self.rng = rng
        self.yy, self.xx = np.mgrid[0:size, 0:size].astype(np.float64)
        self.elements: list[tuple[str, Mask]] = []

    def free(self, mask: Mask) -> bool:
        gap = int(SPEC["defects"]["min_gap_px"])
        if not mask.any():
            return False
        ys, xs = np.nonzero(mask)
        y0, y1 = max(int(ys.min()) - gap, 0), int(ys.max()) + gap + 1
        x0, x1 = max(int(xs.min()) - gap, 0), int(xs.max()) + gap + 1
        return not any(m[y0:y1, x0:x1].any() for _, m in self.elements)

    def place(self, cls: str, draw: Callable[[], Mask]) -> None:
        for _ in range(64):
            mask = draw()
            if self.free(mask):
                self.elements.append((cls, mask))
                return
        raise SyntheticGenerationError("could not place a non-overlapping element")

    def spot(self, center: tuple[float, float] | None = None) -> Mask:
        d = SPEC["defects"]
        rx, ry = (
            _randint(self.rng, d["spot_radius_px"]),
            _randint(self.rng, d["spot_radius_px"]),
        )
        margin = max(rx, ry) + 2
        if center is None:
            cx = _uniform(self.rng, (margin, self.size - margin))
            cy = _uniform(self.rng, (margin, self.size - margin))
        else:
            cx, cy = center
        return ((self.xx - cx) / rx) ** 2 + ((self.yy - cy) / ry) ** 2 <= 1.0

    def cluster_spot(self, cx: float, cy: float, radius: float) -> Mask:
        angle = _uniform(self.rng, (0.0, 2 * math.pi))
        dist = radius * math.sqrt(_uniform(self.rng, (0.0, 1.0)))
        r = _randint(self.rng, (2, 4))
        x = cx + dist * math.cos(angle)
        y = cy + dist * math.sin(angle)
        return ((self.xx - x) ** 2 + (self.yy - y) ** 2) <= r * r

    def scratch(self) -> Mask:
        d = SPEC["defects"]
        length = _uniform(self.rng, d["scratch_length_frac"]) * self.size
        width = _uniform(self.rng, d["scratch_width_px"])
        angle = _uniform(self.rng, (0.0, math.pi))
        dx, dy = length / 2 * math.cos(angle), length / 2 * math.sin(angle)
        margin = width + 2
        cx = _uniform(self.rng, (abs(dx) + margin, self.size - abs(dx) - margin))
        cy = _uniform(self.rng, (abs(dy) + margin, self.size - abs(dy) - margin))
        ax, ay, bx, by = cx - dx, cy - dy, cx + dx, cy + dy
        vx, vy = bx - ax, by - ay
        t = np.clip(
            ((self.xx - ax) * vx + (self.yy - ay) * vy) / (vx * vx + vy * vy), 0, 1
        )
        dist = np.hypot(self.xx - (ax + t * vx), self.yy - (ay + t * vy))
        return dist <= width / 2

    def ring(self) -> Mask:
        d = SPEC["defects"]
        radius = _uniform(self.rng, d["ring_radius_frac"]) * self.size
        width = _uniform(self.rng, d["ring_width_px"])
        margin = radius + width + 2
        cx = _uniform(self.rng, (margin, self.size - margin))
        cy = _uniform(self.rng, (margin, self.size - margin))
        dist = np.hypot(self.xx - cx, self.yy - cy)
        return (dist >= radius - width / 2) & (dist <= radius + width / 2)

    def ood_square(self) -> Mask:
        d = SPEC["defects"]
        side = _randint(self.rng, d["ood_square_px"])
        x0 = _randint(self.rng, (2, self.size - side - 2))
        y0 = _randint(self.rng, (2, self.size - side - 2))
        mask = np.zeros((self.size, self.size), dtype=np.bool_)
        mask[y0 : y0 + side, x0 : x0 + side] = True
        return mask


def _surface(canvas: _Canvas, profile: str) -> Array:
    s, rng = SPEC["surface"], canvas.rng
    size = canvas.size
    base = _uniform(rng, s["base_level"])
    theta = _uniform(rng, (0.0, 2 * math.pi))
    gradient = _uniform(rng, s["illumination_gradient"])
    image = base + gradient * (
        (canvas.xx * math.cos(theta) + canvas.yy * math.sin(theta)) / size - 0.5
    )
    mark_theta = _uniform(rng, (0.0, math.pi))
    period = _uniform(rng, s["machining_mark_period_px"])
    image += _uniform(rng, s["machining_mark_amplitude"]) * np.sin(
        2
        * math.pi
        * (canvas.xx * math.cos(mark_theta) + canvas.yy * math.sin(mark_theta))
        / period
    )
    if profile == "acquisition_noise":
        p = SPEC["domain_randomization"]["acquisition_noise"]
        image += _uniform(rng, p["row_banding"]) * rng.standard_normal(size)[:, None]
        r = np.hypot(canvas.xx - size / 2, canvas.yy - size / 2) / (size / math.sqrt(2))
        image *= 1.0 - _uniform(rng, p["vignetting"]) * r**2
    return image


def _draw_family(canvas: _Canvas, family: str) -> str:
    """Place the family's elements; returns the domain-randomization profile."""
    d = SPEC["defects"]
    if family in {"SV-02", "SV-08"}:
        canvas.place("spot", canvas.spot)
    elif family == "SV-03":
        for _ in range(_randint(canvas.rng, d["multiple_spots"])):
            canvas.place("spot", canvas.spot)
    elif family == "SV-04":
        radius = _uniform(canvas.rng, d["cluster_radius_frac"]) * canvas.size
        margin = radius + 6
        cx = _uniform(canvas.rng, (margin, canvas.size - margin))
        cy = _uniform(canvas.rng, (margin, canvas.size - margin))
        for _ in range(_randint(canvas.rng, d["cluster_spots"])):
            canvas.place("spot", lambda: canvas.cluster_spot(cx, cy, radius))
    elif family == "SV-05":
        canvas.place("ring", canvas.ring)
    elif family == "SV-06":
        canvas.place("scratch", canvas.scratch)
    elif family == "SV-07":
        canvas.place("scratch", canvas.scratch)
        canvas.place("spot", canvas.spot)
    elif family == "SV-10":
        canvas.place("unknown_pattern", canvas.ood_square)
    elif family not in {"SV-01", "SV-09"}:
        raise SyntheticGenerationError("unknown scenario family")
    return "acquisition_noise" if family == "SV-09" else "default"


def _box(mask: Mask) -> Box:
    ys, xs = np.nonzero(mask)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def render(family: str, size: int, seed: int, name: str) -> SyntheticImage:
    rng = np.random.default_rng(seed)
    canvas = _Canvas(size, rng)
    profile = _draw_family(canvas, family)
    image = _surface(canvas, profile)
    contrast_key = "low_contrast" if family == "SV-08" else "standard_contrast"
    for cls, mask in canvas.elements:
        contrast = _uniform(rng, SPEC["difficulty"][contrast_key])
        if cls == "unknown_pattern":
            cell = _randint(rng, SPEC["defects"]["ood_cell_px"])
            checker = ((canvas.xx // cell + canvas.yy // cell) % 2) * 2 - 1
            image = np.where(mask, image + contrast * checker, image)
        else:
            polarity = (
                -1.0 if rng.uniform() < 0.7 else 1.0
            )  # pits/scratches mostly dark
            image = np.where(mask, image + polarity * contrast, image)
    sigma = _uniform(rng, SPEC["domain_randomization"][profile]["grain_sigma"])
    image = np.clip(image + rng.normal(0.0, sigma, image.shape), 0.0, 1.0)
    union = np.zeros((size, size), dtype=np.bool_)
    for _, mask in canvas.elements:
        union |= mask
    elements = tuple(Element(cls, _box(mask)) for cls, mask in canvas.elements)
    return SyntheticImage(
        name=name,
        family=family,
        sub_seed=seed,
        png=encode_gray_png(image),
        mask_png=encode_gray_png(union.astype(np.float64)),
        elements=elements,
        mask=union,
    )


def generate(master_seed: int, per_family: int, size: int) -> list[SyntheticImage]:
    """Deterministic SV-01..SV-10 dataset: ``per_family`` images of each family."""
    if type(master_seed) is not int or master_seed < 0:
        raise SyntheticGenerationError("master_seed: non-negative int required")
    if type(per_family) is not int or not 1 <= per_family <= 10_000:
        raise SyntheticGenerationError("per_family: int in 1..10000 required")
    if type(size) is not int or not 256 <= size <= 2048:
        raise SyntheticGenerationError("size: int in 256..2048 required")
    images: list[SyntheticImage] = []
    index = 0
    for family in FAMILIES:
        for _ in range(per_family):
            seed = sub_seed(master_seed, index)
            images.append(render(family, size, seed, f"sv-{index:05d}"))
            index += 1
    return images


def validate(images: Sequence[SyntheticImage]) -> dict[str, Any]:
    """SyntheticDataValidationReport for the schema and domain checks of one run.

    Covers geometry consistency (SYN-INV-10), family coverage, duplicate images and
    whether the run exercises every Vision mode the WP names. It does not seal the
    data: leakage, distribution and human review belong to later lifecycle states.
    """
    failures: list[str] = []
    names = Counter(image.name for image in images)
    if any(count > 1 for count in names.values()):
        failures.append("duplicate sample name")
    pixels = Counter(hashlib.sha256(image.png).hexdigest() for image in images)
    if any(count > 1 for count in pixels.values()):
        failures.append("duplicate image bytes")
    for image in images:
        if image.family not in FAMILIES:
            failures.append(f"{image.name}: unknown family")
            continue
        if bool(image.elements) != bool(image.mask.any()):
            failures.append(f"{image.name}: mask and elements disagree")
        union = np.zeros_like(image.mask)
        for element in image.elements:
            x0, y0, x1, y1 = element.box
            region = image.mask[y0:y1, x0:x1]
            if element.cls not in ELEMENT_CLASSES or not region.any():
                failures.append(f"{image.name}: invalid element")
                continue
            if not (
                region[0, :].any()
                and region[-1, :].any()
                and region[:, 0].any()
                and region[:, -1].any()
            ):
                failures.append(f"{image.name}: box is not tight on the mask")
            union[y0:y1, x0:x1] |= region
        if not np.array_equal(union, image.mask):
            failures.append(f"{image.name}: mask has pixels outside every box")
        ood = any(e.cls == "unknown_pattern" for e in image.elements)
        if ood != (image.family in OOD_FAMILIES):
            failures.append(f"{image.name}: OOD class outside the OOD family")
    families = Counter(image.family for image in images)
    classes = Counter(e.cls for image in images for e in image.elements)
    modes = {
        "classification": len(families) >= 2,
        "localization": sum(classes.values()) > 0,
        "segmentation": any(image.mask.any() for image in images),
        "anomaly": families["SV-01"] > 0 and sum(classes.values()) > 0,
        "ood_unknown": families["SV-10"] > 0,
        "spatial_pattern": all(families[f] > 0 for f in ("SV-04", "SV-05", "SV-06")),
        "low_contrast": families["SV-08"] > 0,
        "acquisition_noise": families["SV-09"] > 0,
    }
    missing = sorted(set(FAMILIES) - set(families))
    if missing:
        failures.append("missing families: " + ", ".join(missing))
    failures.extend(f"mode not exercised: {m}" for m, ok in modes.items() if not ok)
    return {
        "schema": "vision.synthetic-validation-report/v1",
        "generator_version": GENERATOR_VERSION,
        "lifecycle_state": "DOMAIN_VALIDATED" if not failures else "GENERATED",
        "status": "PASSED" if not failures else "FAILED",
        "sample_count": len(images),
        "families": dict(sorted(families.items())),
        "element_classes": dict(sorted(classes.items())),
        "modes": modes,
        "failures": failures[:50],
    }


def export(images: Sequence[SyntheticImage], out_dir: Path) -> dict[str, Any]:
    """Write images, masks, YOLO labels and annotations; return the file manifest."""
    if out_dir.exists() and any(out_dir.iterdir()):
        raise SyntheticGenerationError("export directory must be empty")
    for sub in ("images", "masks", "labels"):
        (out_dir / sub).mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {}

    def put(relative: str, data: bytes) -> None:
        (out_dir / relative).write_bytes(data)
        files[relative] = hashlib.sha256(data).hexdigest()

    annotations: list[dict[str, Any]] = []
    for image in images:
        size = image.mask.shape[0]
        put(f"images/{image.name}.png", image.png)
        put(f"masks/{image.name}.png", image.mask_png)
        lines: list[str] = []
        for e in image.elements:
            x0, y0, x1, y1 = e.box
            lines.append(
                f"{ELEMENT_CLASSES.index(e.cls)} {(x0 + x1) / 2 / size:.6f} "
                f"{(y0 + y1) / 2 / size:.6f} {(x1 - x0) / size:.6f} {(y1 - y0) / size:.6f}"
            )
        put(
            f"labels/{image.name}.txt",
            ("\n".join(lines) + "\n" if lines else "").encode(),
        )
        annotations.append({**image.annotation, "digest": image.digest})
    body = json.dumps(
        {
            "generator_version": GENERATOR_VERSION,
            "classes": list(ELEMENT_CLASSES),
            "training_classes": list(TRAINING_CLASSES),
            "ood_families": sorted(OOD_FAMILIES),
            "samples": annotations,
        },
        indent=1,
    ).encode()
    put("annotations.json", body)
    manifest = {
        "schema": "vision.synthetic-export/v1",
        "files": dict(sorted(files.items())),
    }
    (out_dir / "MANIFEST.json").write_text(
        json.dumps(manifest, indent=1) + "\n", "utf-8"
    )
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vision_service.synthetic")
    parser.add_argument("record", type=Path, help="committed DatasetVersion record")
    parser.add_argument("out_dir", type=Path)
    args = parser.parse_args(argv)
    record: Path = args.record
    try:
        register = load_register(record.parents[2] / "rights-register.json")
        item = load_version(record, register)
    except DatasetGovernanceError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}))
        return 1
    if item.generator is None or item.generator["entrypoint"] != ENTRYPOINT:
        print(
            json.dumps(
                {"status": "FAILED", "error": "record is not from this generator"}
            )
        )
        return 1
    images = generate(**item.generator["config"])
    report = validate(images)
    produced = content_hash(
        tuple({"name": i.name, "sha256": i.digest, "label": i.label} for i in images)
    )
    if produced != item.content_hash or report["status"] != "PASSED":
        print(
            json.dumps(
                {
                    "status": "FAILED",
                    "error": "content hash or validation mismatch",
                    "validation": report,
                }
            )
        )
        return 1
    export(images, args.out_dir)
    print(
        json.dumps(
            {"status": "OK", "dataset": item.key, "validation": report}, indent=1
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
