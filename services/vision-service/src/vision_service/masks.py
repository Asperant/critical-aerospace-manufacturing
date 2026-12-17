"""Segmentation mask artifacts (WP-VIS-003; FR-VIS-004).

A defect mask is stored as its own artifact version and referenced from the
InspectionObservation by ``defects[].mask_artifact`` (``cap.artifact-ref/v1``
identity: artifact_id, version, artifact_type, checksum). Rules:

- format ``png-mask/1``: 8-bit grayscale PNG, non-interlaced, values exactly 0 or
  255, at the source image's resolution (pixel (x, y) of the mask is pixel (x, y)
  of the inspected image). Encoding is deterministic: identical masks give
  identical bytes and checksum;
- artifact type ``inspection_mask``, owner ``vision-service``; context,
  classification and retention class are inherited from the source image, and
  the source image is its only ``provenance.source_artifacts`` entry, so a mask
  cannot outlive or escape the image it describes;
- a mask is read back only through the store's AVAILABLE + checksum path and is
  rejected unless it is binary, decodable, and the size of its source image.
"""

from __future__ import annotations

import struct
import zlib
from collections.abc import Mapping
from typing import Any, cast

import numpy as np
from cap_artifacts import ArtifactReference, ArtifactStore
from numpy.typing import NDArray

from vision_service.png import ImageDecodeError, decode_png

MASK_ARTIFACT_TYPE = "inspection_mask"
MASK_FORMAT = "png-mask/1"
MASK_CONTENT_TYPE = "image/png"
MASK_OWNER = "vision-service"
_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class MaskError(ValueError):
    """A mask is malformed, non-binary, or does not belong to its source image."""


def _chunk(kind: bytes, body: bytes) -> bytes:
    crc = zlib.crc32(kind + body) & 0xFFFFFFFF
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)


def encode_mask(mask: NDArray[np.bool_]) -> bytes:
    """Boolean (height, width) mask -> deterministic ``png-mask/1`` bytes."""
    if mask.ndim != 2 or mask.dtype != np.bool_ or 0 in mask.shape:
        raise MaskError("mask must be a non-empty 2-D boolean array")
    height, width = mask.shape
    rows = np.zeros((height, width + 1), np.uint8)  # filter byte 0 per row
    rows[:, 1:] = mask.astype(np.uint8) * 255
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        _SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(rows.tobytes(), 9))
        + _chunk(b"IEND", b"")
    )


def decode_mask(data: bytes) -> NDArray[np.bool_]:
    """``png-mask/1`` bytes -> boolean (height, width) mask; strict."""
    try:
        pixels = decode_png(data)
    except ImageDecodeError as exc:
        raise MaskError(f"mask: {exc}") from None
    if pixels.ndim != 3 or pixels.shape[2] != 1:
        raise MaskError("mask: single-channel grayscale required")
    values = pixels[:, :, 0]
    if not np.isin(values, (0, 255)).all():
        raise MaskError("mask: values must be exactly 0 or 255")
    return cast(NDArray[np.bool_], values == 255)


def identity(ref: ArtifactReference) -> dict[str, Any]:
    """The ``mask_artifact`` value of an InspectionObservation defect candidate."""
    data = ref.data
    return {
        "ref_schema": data["schema"],
        "artifact_id": data["artifact_id"],
        "version": data["version"],
        "artifact_type": data["artifact_type"],
        "checksum": dict(cast(dict[str, str], data["checksum"])),
    }


def store_mask(
    store: ArtifactStore,
    mask: NDArray[np.bool_],
    source: ArtifactReference,
    source_shape: tuple[int, int],
    *,
    producer: Mapping[str, str],
) -> ArtifactReference:
    """Store ``mask`` for the image ``source`` (of ``source_shape`` = (height, width))."""
    if source.data["artifact_type"] == MASK_ARTIFACT_TYPE:
        raise MaskError("a mask must describe an image, not another mask")
    if tuple(mask.shape) != tuple(source_shape):
        raise MaskError("mask resolution differs from its source image")
    source_data = source.data
    return store.store(
        encode_mask(mask),
        artifact_type=MASK_ARTIFACT_TYPE,
        artifact_class=source_data["artifact_class"],
        retention_class=source_data["retention_class"],
        content_type=MASK_CONTENT_TYPE,
        format_version=MASK_FORMAT,
        logical_owner=MASK_OWNER,
        producer=dict(producer),
        classification=source_data["classification"],
        context=dict(cast(dict[str, str | None], source_data["context"])),
        provenance={"source_artifacts": [source.artifact_id], "source_refs": []},
    )


def read_mask(
    store: ArtifactStore,
    ref: ArtifactReference,
    source: ArtifactReference,
    source_shape: tuple[int, int],
) -> NDArray[np.bool_]:
    """Read and validate the mask ``ref`` of the image ``source``."""
    data = ref.data
    if (
        data["artifact_type"] != MASK_ARTIFACT_TYPE
        or data["format_version"] != MASK_FORMAT
        or data["content_type"] != MASK_CONTENT_TYPE
    ):
        raise MaskError("not a png-mask/1 inspection_mask artifact")
    provenance = cast(dict[str, list[str]], data["provenance"])
    if provenance["source_artifacts"] != [source.artifact_id]:
        raise MaskError("mask provenance does not name its source image")
    if data["context"] != source.data["context"]:
        raise MaskError("mask context differs from its source image")
    mask = decode_mask(store.read(ref))
    if tuple(mask.shape) != tuple(source_shape):
        raise MaskError("mask resolution differs from its source image")
    return mask
