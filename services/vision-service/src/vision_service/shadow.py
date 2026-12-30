"""Non-publishing inspection with the promoted synthetic detector (WP-VIS-007).

Results are diagnostic only. No routing, approval, or baseline fallback.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy as np
from cap_artifacts import ArtifactReference, IntegrityError, StoreError
from numpy.typing import NDArray

from vision_service.image import decode_image
from vision_service.model_packages import load_packages
from vision_service.pipeline import ArtifactReader
from vision_service.png import ImageDecodeError
from vision_service.preprocessing import MIN_SIDE_PX
from vision_service.promotion import promoted
from vision_service.request import InspectionWork
from vision_service.taint import read_input

# Optional `shadow` extra (opencv, onnxruntime): loaded as untyped modules so type
# checking does not need them installed.
cv2: Any = import_module("cv2")
ort: Any = import_module("onnxruntime")

_PACKAGE = "vision-sv-defect-detector"
_PREP = "letterbox to 256x256 (keep ratio, bilinear, pad 114), BGR->RGB, /255, NCHW float32 (training/evaluate.py letterbox)"
_POST = "per anchor: max class score; keep score >= threshold; per-class NMS IoU 0.7; boxes cx,cy,w,h -> x0,y0,x1,y1 and undo letterbox (evaluate.decode_detect == cpp/ort_infer postprocess)"


@dataclass(frozen=True)
class Box:
    label: str
    score: float
    xyxy: tuple[float, float, float, float]  # original image pixels, uncalibrated


@dataclass(frozen=True)
class ShadowResult:
    request_id: str
    package: str
    sha256: str
    preprocessing: str
    outcome: str
    reason: str | None
    boxes: tuple[Box, ...]
    elapsed_ms: float


def _prepare(pixels: NDArray[np.uint8]) -> tuple[NDArray[np.float32], float, int, int]:
    h, w = pixels.shape[:2]
    rgb = (
        np.repeat(pixels[:, :, :1], 3, axis=2)
        if pixels.shape[2] < 3
        else pixels[:, :, :3]
    )
    ratio = 256 / max(h, w)
    width, height = round(w * ratio), round(h * ratio)
    if min(width, height) < 1:
        raise ImageDecodeError("image too narrow")
    left, top = (256 - width) // 2, (256 - height) // 2
    canvas = np.full((256, 256, 3), 114, dtype=np.uint8)
    canvas[top : top + height, left : left + width] = cv2.resize(
        rgb, (width, height), interpolation=cv2.INTER_LINEAR
    )
    tensor = np.ascontiguousarray(canvas.transpose(2, 0, 1)[None], dtype=np.float32)
    tensor /= 255
    return tensor, ratio, left, top


def _overlap(a: Box, b: Box) -> float:
    x, y, r, s = a.xyxy
    u, v, t, z = b.xyxy
    area = max(0.0, min(r, t) - max(x, u)) * max(0.0, min(s, z) - max(y, v))
    return area / ((r - x) * (s - y) + (t - u) * (z - v) - area)


def _decode(
    output: NDArray[np.float32],
    classes: list[str],
    thresholds: dict[str, float],
    ratio: float,
    left: int,
    top: int,
) -> tuple[Box, ...]:
    if (
        output.ndim != 3
        or output.shape[:2] != (1, 4 + len(classes))
        or not output.shape[2]
        or not np.isfinite(output).all()
    ):
        raise ValueError("invalid detector output")
    scores = output[0, 4:]
    if np.any((scores < 0) | (scores > 1)):
        raise ValueError("invalid confidence")
    candidates: list[Box] = []
    for i, c in enumerate(scores.argmax(axis=0)):
        label = classes[int(c)]
        score = float(scores[c, i])
        if score < thresholds[label]:
            continue
        x, y, w, h = map(float, output[0, :4, i])
        if min(w, h) <= 0:
            raise ValueError("invalid box")
        candidates.append(
            Box(
                label,
                score,
                (
                    (x - w / 2 - left) / ratio,
                    (y - h / 2 - top) / ratio,
                    (x + w / 2 - left) / ratio,
                    (y + h / 2 - top) / ratio,
                ),
            )
        )
    kept: list[Box] = []
    for box in sorted(candidates, key=lambda b: -b.score):
        if all(b.label != box.label or _overlap(b, box) <= 0.7 for b in kept):
            kept.append(box)
    return tuple(kept)


class ShadowDetector:
    """Construct once at startup. Register errors propagate before any inspection."""

    def __init__(self, repo: Path, reader: ArtifactReader, ref: ArtifactReference):
        self.package = promoted(repo)[_PACKAGE].package
        record = load_packages(repo)[self.package]
        artifact = record["artifact"]
        self.digest = str(artifact["sha256"])
        self.prep = str(record["preprocessing"])
        self.session: Any = None
        self.reason = "UNSUPPORTED_ADAPTER"
        if (
            record["task"] != "localization"
            or self.prep != _PREP
            or record["postprocessing"] != _POST
            or artifact["input"] != {"dtype": "float32", "shape": [1, 3, 256, 256]}
        ):
            return
        self.classes: list[str] = record["classes"]
        self.thresholds: dict[str, float] = record["operating_threshold"]["value"]
        if set(self.classes) != set(self.thresholds) or not all(
            0 <= v <= 1 for v in self.thresholds.values()
        ):
            raise ValueError("invalid class thresholds")
        try:
            current = reader.current(ref)
            if (
                current.data["artifact_type"] != "model_weights"
                or current.data["classification"] == "RESTRICTED_ORACLE"
            ):
                self.reason = "INVALID_MODEL_REFERENCE"
                return
            data = reader.read(current)
        except (StoreError, IntegrityError, OSError):
            self.reason = "MODEL_UNAVAILABLE"
            return
        if (
            len(data) != artifact["bytes"]
            or hashlib.sha256(data).hexdigest() != self.digest
        ):
            self.reason = "MODEL_DIGEST_MISMATCH"
            return
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        self.session = ort.InferenceSession(
            data, options, providers=["CPUExecutionProvider"]
        )

    def inspect(self, work: InspectionWork, reader: ArtifactReader) -> ShadowResult:
        start = perf_counter()

        def result(reason: str | None, boxes: tuple[Box, ...] = ()) -> ShadowResult:
            return ShadowResult(
                work.inspection_request_id,
                self.package,
                self.digest,
                self.prep,
                "NOT_EVALUATED" if reason else "EVALUATED",
                reason,
                boxes,
                (perf_counter() - start) * 1000,
            )

        if self.session is None:
            return result(self.reason)
        data = read_input(reader, work.artifact)
        try:
            pixels = decode_image(data, str(work.artifact.data["content_type"]))
            if min(pixels.shape[:2]) < MIN_SIDE_PX:
                return result("IMAGE_TOO_SMALL")
            tensor, r, left, top = _prepare(pixels)
        except ImageDecodeError:
            return result("INVALID_IMAGE")
        output: Any = self.session.run(
            None, {self.session.get_inputs()[0].name: tensor}
        )[0]
        try:
            boxes = _decode(output, self.classes, self.thresholds, r, left, top)
        except ValueError:
            return result("INVALID_MODEL_OUTPUT")
        return result(None, boxes)
