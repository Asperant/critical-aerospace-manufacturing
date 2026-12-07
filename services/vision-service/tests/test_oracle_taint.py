"""TEST-VIS-ORACLE-NEG: Oracle/evaluator labels never become Vision runtime inputs
(WP-VIS-009, FR-VIS-013, 02 DATA-INV-19/20 and the Oracle taint rule).

Each case is a negative path: a tainted or unverifiable input is rejected before
any byte is read and produces no observation, or an embedded label demonstrably
has no effect on the observation. Images are SYNTHETIC TEST images built here.
"""

from __future__ import annotations

import copy
import json
import struct
import zlib
from io import BytesIO
from typing import Any, cast

import numpy as np
import pytest
from cap_artifacts import ArtifactReference, ArtifactStore, S3Client
from cap_contracts import BoundaryValidator
from conftest import (
    MemoryS3,
    as_ref,
    chunk,
    encode_png,
    gray,
    reference_for,
    request_for,
    store_with,
    textured,
)
from PIL import Image
from vision_service import OracleTaintError, RequestError, inspect, parse_request
from vision_service.taint import (
    LINEAGE_REF_KINDS,
    OPERATIONAL_CLASSIFICATIONS,
    check_input_artifact,
)

OBSERVATION_ID = "0e9c1d7a-4b2f-4c3d-9e8f-1a2b3c4d5e6f"
EVALUATOR_UUID = "7f3e2d1c-0b9a-4876-9543-210fedcba987"


def defect_image() -> np.ndarray[Any, np.dtype[np.uint8]]:
    image = textured(seed=5)
    image[30:33, 20:26] = 1.0
    return gray(image)


IMAGE = encode_png(defect_image())


class TrackingStore(ArtifactStore):
    """A real ArtifactStore whose registry view may differ from the request's copy
    of the reference, and which records whether bytes were read."""

    def __init__(self, ref: dict[str, Any], data: bytes, registered: dict[str, Any]):
        client = MemoryS3()
        client.put(ref, data)
        registry = _Registry(ArtifactReference.from_dict(registered))
        super().__init__(cast(S3Client, client), registry=registry)
        self.reads = 0

    def read(self, ref: ArtifactReference) -> bytes:
        self.reads += 1
        return super().read(ref)


class _Registry:
    def __init__(self, found: ArtifactReference) -> None:
        self.found = found

    def reserve(self, ref: ArtifactReference) -> None:
        raise AssertionError("Vision never reserves artifacts")

    def transition(self, ref: ArtifactReference, status: str) -> ArtifactReference:
        raise AssertionError("Vision never transitions artifacts")

    def get(self, artifact_id: str, version: int) -> ArtifactReference | None:
        return self.found


def run(ref: dict[str, Any], reader: Any, clock: Any) -> dict[str, Any]:
    return inspect(
        parse_request(request_for(ref)),
        reader,
        observation_id=OBSERVATION_ID,
        clock=clock,
    )


# --- input allowlist on the requester's reference ----------------------------


@pytest.mark.parametrize("level", sorted(OPERATIONAL_CLASSIFICATIONS))
def test_operational_classifications_are_admitted(level: str) -> None:
    parse_request(request_for(reference_for(IMAGE, classification=level)))


def test_oracle_classification_is_rejected_as_taint() -> None:
    request = request_for(reference_for(IMAGE, classification="RESTRICTED_ORACLE"))
    with pytest.raises(OracleTaintError, match="artifact/classification"):
        parse_request(request)
    # Taint rejection is a request rejection for every existing caller.
    assert issubclass(OracleTaintError, RequestError)


def test_allowlist_is_closed_over_every_known_level() -> None:
    from cap_artifacts.conventions import CLASSIFICATIONS

    assert {"RESTRICTED_ORACLE"} == CLASSIFICATIONS - OPERATIONAL_CLASSIFICATIONS
    assert {"inspection_request"} == LINEAGE_REF_KINDS


def test_derived_artifact_with_unverifiable_lineage_is_rejected() -> None:
    ref = reference_for(IMAGE)
    ref["provenance"]["source_artifacts"] = [EVALUATOR_UUID]
    with pytest.raises(OracleTaintError, match="source_artifacts"):
        parse_request(request_for(ref))


@pytest.mark.parametrize(
    "source_ref",
    [
        "evaluation_run:ER-1",
        "oracle_fault:OF-7",
        "ground_truth:GT-3",
        "latent_defect:LD-1",
        "scenario:GS-01",
    ],
)
def test_evaluator_or_unknown_lineage_kind_is_rejected(source_ref: str) -> None:
    ref = reference_for(IMAGE)
    ref["provenance"]["source_refs"] = ["inspection_request:IR-1", source_ref]
    with pytest.raises(OracleTaintError, match="source_refs"):
        parse_request(request_for(ref))


def test_rejection_messages_never_echo_values() -> None:
    ref = reference_for(IMAGE)
    ref["provenance"]["source_refs"] = ["ground_truth:CRACK-AT-X20-Y30"]
    with pytest.raises(OracleTaintError) as raised:
        parse_request(request_for(ref))
    assert "CRACK" not in str(raised.value)


# --- the store's view is authoritative: no laundering by relabelling ---------


@pytest.mark.parametrize(
    "taint",
    [
        {"classification": "RESTRICTED_ORACLE"},
        {
            "provenance": {
                "source_artifacts": [],
                "source_refs": ["evaluation_run:ER-9"],
            }
        },
        {"provenance": {"source_artifacts": [EVALUATOR_UUID], "source_refs": []}},
    ],
)
def test_relabelled_reference_is_rejected_before_any_read(
    taint: dict[str, Any], clock: Any
) -> None:
    claimed = reference_for(IMAGE)
    registered = copy.deepcopy(claimed)
    registered.update(copy.deepcopy(taint))
    store = TrackingStore(claimed, IMAGE, registered)
    with pytest.raises(OracleTaintError):
        run(claimed, store, clock)
    assert store.reads == 0


def test_clean_registry_view_is_read_once(
    clock: Any, observation_validator: BoundaryValidator
) -> None:
    ref = reference_for(IMAGE)
    store = TrackingStore(ref, IMAGE, ref)
    observation = run(ref, store, clock)
    observation_validator.validate(observation, role="producer")
    assert store.reads == 1 and observation["outcome"] == "DEFECT_CANDIDATES"


def test_guard_checks_the_reference_it_is_given() -> None:
    with pytest.raises(OracleTaintError):
        check_input_artifact(
            as_ref(reference_for(IMAGE, classification="RESTRICTED_ORACLE"))
        )


# --- embedded labels never reach inference -----------------------------------


def with_png_text(data: bytes, entries: dict[str, str]) -> bytes:
    """Insert tEXt/zTXt chunks after IHDR (8-byte signature + 25-byte IHDR chunk)."""
    extra = b""
    for key, value in entries.items():
        extra += chunk(b"tEXt", key.encode() + b"\x00" + value.encode())
        extra += chunk(
            b"zTXt", key.encode() + b"\x00\x00" + zlib.compress(value.encode())
        )
    return data[:33] + extra + data[33:]


def perception(observation: dict[str, Any]) -> dict[str, Any]:
    return {
        key: observation[key]
        for key in (
            "outcome",
            "review_required",
            "data_quality",
            "defects",
            "image_anomaly_score",
            "pipeline_identity",
        )
    }


LABELS = {
    "oracle_label": "NO_DEFECT",
    "ground_truth": "clean",
    "defect_present": "false",
    "scenario_id": "GS-01",
}


def test_png_text_labels_do_not_change_the_observation(
    clock: Any, observation_validator: BoundaryValidator
) -> None:
    labelled = with_png_text(IMAGE, LABELS)
    assert struct.unpack(">I", labelled[8:12])[0] == 13  # IHDR stays first
    plain_ref, labelled_ref = reference_for(IMAGE), reference_for(labelled)
    plain = run(plain_ref, store_with(plain_ref, IMAGE), clock)
    tainted = run(labelled_ref, store_with(labelled_ref, labelled), clock)
    observation_validator.validate(tainted, role="producer")
    assert tainted["outcome"] == "DEFECT_CANDIDATES"
    assert perception(tainted) == perception(plain)
    assert not any(value in json.dumps(tainted) for value in LABELS.values())


def test_jpeg_comment_and_exif_labels_do_not_change_the_observation(
    clock: Any,
) -> None:
    pixels = Image.fromarray(defect_image()[:, :, 0])

    def jpeg(**extra: Any) -> bytes:
        out = BytesIO()
        pixels.save(out, format="JPEG", quality=95, **extra)
        return out.getvalue()

    exif = Image.Exif()
    exif[0x010E] = "ground_truth=clean"  # ImageDescription
    exif[0x9286] = "oracle_label=NO_DEFECT"  # UserComment
    plain_data = jpeg()
    labelled_data = jpeg(comment=b"defect_present=false", exif=exif.tobytes())
    assert labelled_data != plain_data

    def observe(data: bytes) -> dict[str, Any]:
        ref = reference_for(data, content_type="image/jpeg", format_version="jpeg/1")
        return run(ref, store_with(ref, data), clock)

    assert perception(observe(labelled_data)) == perception(observe(plain_data))


def test_observation_carries_no_input_lineage_or_classification(clock: Any) -> None:
    ref = reference_for(IMAGE)
    observation = run(ref, store_with(ref, IMAGE), clock)
    text = json.dumps(observation)
    assert "inspection_request:IR-2026-0001" not in text
    assert "classification" not in text and "provenance" not in text
