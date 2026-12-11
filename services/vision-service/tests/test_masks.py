"""TEST-VIS-003-001 (TEST-VIS-PIPELINE): segmentation mask artifacts (WP-VIS-003).

Masks go through the real ArtifactStore write/verify/read path over an in-memory
S3 client and are referenced from a schema-valid InspectionObservation.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any, cast

import numpy as np
import pytest
from cap_artifacts import ArtifactReference, ArtifactStore, S3Client
from cap_artifacts.integrity import IntegrityError
from cap_contracts import BoundaryValidator
from conftest import as_ref, encode_png, reference_for
from numpy.typing import NDArray
from vision_service.masks import (
    MASK_ARTIFACT_TYPE,
    MaskError,
    decode_mask,
    encode_mask,
    identity,
    read_mask,
    store_mask,
)

PRODUCER = {"service": "vision-service", "version": "0.1.0"}
SHAPE = (48, 32)


class FullMemoryS3:
    """The S3Client methods ArtifactStore.store/read use."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def list_keys(self, bucket: str, prefix: str) -> list[str]:
        return [k for b, k in self.objects if b == bucket and k.startswith(prefix)]

    def put_object(
        self, bucket: str, key: str, data: bytes, content_type: str, sha256: str
    ) -> None:
        self.objects[(bucket, key)] = data

    def get_object(self, bucket: str, key: str) -> bytes:
        return self.objects[(bucket, key)]

    def delete_object(self, bucket: str, key: str) -> None:
        self.objects.pop((bucket, key), None)


@pytest.fixture
def s3() -> FullMemoryS3:
    return FullMemoryS3()


@pytest.fixture
def store(s3: FullMemoryS3) -> ArtifactStore:
    return ArtifactStore(
        cast(S3Client, s3), clock=lambda: datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    )


@pytest.fixture
def source() -> ArtifactReference:
    image = encode_png(np.zeros((*SHAPE, 1), np.uint8))
    return as_ref(reference_for(image))


def blob() -> NDArray[np.bool_]:
    mask = np.zeros(SHAPE, bool)
    mask[10:20, 5:9] = True
    mask[30, 30] = True
    return mask


def test_mask_png_round_trip_is_exact_and_deterministic() -> None:
    mask = blob()
    data = encode_mask(mask)
    assert data == encode_mask(mask.copy())
    assert np.array_equal(decode_mask(data), mask)
    assert np.array_equal(
        decode_mask(encode_mask(np.zeros(SHAPE, bool))), np.zeros(SHAPE, bool)
    )


@pytest.mark.parametrize(
    "bad",
    [np.zeros((4, 4), np.uint8), np.zeros((2, 2, 2), bool), np.zeros((0, 3), bool)],
)
def test_encode_refuses_non_boolean_or_non_2d(bad: NDArray[Any]) -> None:
    with pytest.raises(MaskError):
        encode_mask(bad)


def test_decode_refuses_grey_levels_and_colour() -> None:
    grey = np.full((*SHAPE, 1), 128, np.uint8)
    with pytest.raises(MaskError, match="0 or 255"):
        decode_mask(encode_png(grey))
    with pytest.raises(MaskError, match="single-channel"):
        decode_mask(encode_png(np.zeros((*SHAPE, 3), np.uint8)))
    with pytest.raises(MaskError):
        decode_mask(b"not a png")


def test_store_inherits_source_scope_and_links_provenance(
    store: ArtifactStore, source: ArtifactReference
) -> None:
    ref = store_mask(store, blob(), source, SHAPE, producer=PRODUCER)
    data = ref.data
    assert ref.lifecycle_status == "AVAILABLE"
    assert data["artifact_type"] == MASK_ARTIFACT_TYPE
    assert data["format_version"] == "png-mask/1"
    assert data["logical_owner"] == "vision-service"
    for key in ("context", "classification", "retention_class", "artifact_class"):
        assert data[key] == source.data[key]
    assert data["provenance"] == {
        "source_artifacts": [source.artifact_id],
        "source_refs": [],
    }
    assert np.array_equal(read_mask(store, ref, source, SHAPE), blob())


def test_mask_must_match_source_resolution(
    store: ArtifactStore, source: ArtifactReference
) -> None:
    with pytest.raises(MaskError, match="resolution"):
        store_mask(
            store,
            np.zeros((SHAPE[0], SHAPE[1] + 1), bool),
            source,
            SHAPE,
            producer=PRODUCER,
        )
    ref = store_mask(store, blob(), source, SHAPE, producer=PRODUCER)
    with pytest.raises(MaskError, match="resolution"):
        read_mask(store, ref, source, (SHAPE[0] + 1, SHAPE[1]))


def test_mask_of_a_mask_is_refused(
    store: ArtifactStore, source: ArtifactReference
) -> None:
    ref = store_mask(store, blob(), source, SHAPE, producer=PRODUCER)
    with pytest.raises(MaskError, match="image"):
        store_mask(store, blob(), ref, SHAPE, producer=PRODUCER)


def test_read_refuses_foreign_or_wrong_type_masks(
    store: ArtifactStore, source: ArtifactReference
) -> None:
    ref = store_mask(store, blob(), source, SHAPE, producer=PRODUCER)
    other = store.store(
        encode_png(np.zeros((*SHAPE, 1), np.uint8)),
        artifact_type="inspection_image",
        artifact_class="OPERATIONAL_EVIDENCE",
        retention_class="RC-B",
        content_type="image/png",
        format_version="png/1",
        logical_owner="vision-service",
        producer=PRODUCER,
        classification="INTERNAL",
        context=source.data["context"],
    )
    with pytest.raises(MaskError, match="provenance"):
        read_mask(store, ref, other, SHAPE)
    moved = copy.deepcopy(source.to_dict())
    moved["context"]["world_id"] = "world-dev-002"
    with pytest.raises(MaskError, match="context"):
        read_mask(store, ref, as_ref(moved), SHAPE)
    with pytest.raises(MaskError, match="inspection_mask"):
        read_mask(store, source, source, SHAPE)


def test_tampered_mask_bytes_are_never_decoded(
    store: ArtifactStore, s3: FullMemoryS3, source: ArtifactReference
) -> None:
    ref = store_mask(store, blob(), source, SHAPE, producer=PRODUCER)
    storage = ref.data["storage"]
    s3.objects[(storage["bucket"], storage["key"])] = encode_mask(~blob())
    with pytest.raises(IntegrityError):
        read_mask(store, ref, source, SHAPE)


def test_observation_references_the_mask_by_identity(
    store: ArtifactStore,
    source: ArtifactReference,
    clock: Any,
    observation_validator: BoundaryValidator,
) -> None:
    from conftest import gray
    from test_pipeline import run, with_defect

    ref = store_mask(store, blob(), source, SHAPE, producer=PRODUCER)
    observation = run(encode_png(gray(with_defect())), clock, observation_validator)
    observation["defects"][0]["mask_artifact"] = identity(ref)
    observation_validator.validate(observation, role="producer")
    observation_validator.validate(observation, role="consumer")
    assert (
        observation["defects"][0]["mask_artifact"]["checksum"] == ref.data["checksum"]
    )
