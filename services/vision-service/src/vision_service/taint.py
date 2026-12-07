"""Oracle-taint guard for Vision runtime inputs (WP-VIS-009, FR-VIS-013).

02 §"Oracle / Evaluator Architecture": any data that has touched the Oracle
channel is permanently evaluator-only and can never re-enter an operational data
path, even indirectly (DATA-INV-19, DATA-INV-20). Vision therefore admits an input
artifact only when every property that could carry Oracle taint is on an explicit
allowlist. Anything else (an unknown classification, an unverifiable derivation,
an evaluator lineage reference) is rejected before a single byte is read:

- classification must be an operational level; RESTRICTED_ORACLE and any level
  this module does not know are refused;
- artifact_type must be an inspection image;
- provenance.source_artifacts must be empty: Vision cannot verify the
  classification of upstream versions (the reference names no version), so a
  derived image is refused rather than trusted;
- every provenance.source_refs kind must be an operational request identity.

The check runs twice: on the reference the requester supplied (parse time) and on
the reference the artifact store holds when the bytes are read, so a request
cannot launder an Oracle artifact by re-labelling its own copy of the reference.

Pixels are the only content the pipeline consumes; image metadata (PNG text
chunks, JPEG comments/EXIF) never reaches inference (see png.py / image.py).
"""

from __future__ import annotations

from typing import Any, Protocol, cast

from cap_artifacts import ArtifactReference

from vision_service.errors import OracleTaintError

OPERATIONAL_CLASSIFICATIONS = frozenset({"PUBLIC_INTERNAL", "INTERNAL", "SENSITIVE"})
INPUT_ARTIFACT_TYPES = frozenset({"inspection_image"})
LINEAGE_REF_KINDS = frozenset({"inspection_request"})


class VerifiedReader(Protocol):
    """cap_artifacts.ArtifactStore satisfies this."""

    def current(self, ref: ArtifactReference) -> ArtifactReference: ...

    def read(self, ref: ArtifactReference) -> bytes: ...


def check_input_artifact(ref: ArtifactReference) -> None:
    """Raise OracleTaintError unless `ref` is an admissible operational input."""
    data = ref.data
    if data["classification"] not in OPERATIONAL_CLASSIFICATIONS:
        raise OracleTaintError(
            "artifact/classification: Oracle/evaluator-only and unknown levels are not Vision input"
        )
    if data["artifact_type"] not in INPUT_ARTIFACT_TYPES:
        raise OracleTaintError(
            f"artifact/artifact_type: expected one of {sorted(INPUT_ARTIFACT_TYPES)}"
        )
    provenance = cast(dict[str, Any], data["provenance"])
    if provenance["source_artifacts"]:
        raise OracleTaintError(
            "artifact/provenance/source_artifacts: derived artifacts have unverifiable lineage"
        )
    kinds = {str(item).split(":", 1)[0] for item in provenance["source_refs"]}
    if not kinds <= LINEAGE_REF_KINDS:
        raise OracleTaintError(
            "artifact/provenance/source_refs: only "
            f"{sorted(LINEAGE_REF_KINDS)} lineage is Vision input"
        )


def read_input(reader: VerifiedReader, ref: ArtifactReference) -> bytes:
    """Bytes of `ref`, only if the store's own view of it is admissible."""
    check_input_artifact(reader.current(ref))
    return reader.read(ref)
