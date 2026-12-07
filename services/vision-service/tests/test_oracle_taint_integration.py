"""TEST-VIS-ORACLE-NEG against REAL SeaweedFS (WP-VIS-009, FR-VIS-013).

Runs in t1-integration after `infra/compose/stack.sh up infra`, with the
environment from `stack.sh env`. ci-scope selects that job when this file or
`vision_service/taint.py` changes. Missing infrastructure fails, it never skips.
Oracle-classified and evaluator-lineage images are really written by the writer
identity; the Vision path with the reader identity must refuse them without
producing an observation. The relabelling case uses a REAL object store with an
in-test registry view, because the production Vision reader is not yet bound to
the artifact registry (see evidence/WP-VIS-009).
"""

from __future__ import annotations

import copy
from typing import Any, cast

import pytest
from cap_artifacts import ArtifactReference, ArtifactStore
from conftest import encode_png, gray, request_for, textured
from test_pipeline_integration import CONTEXT, OBSERVATION_ID, stores
from vision_service import OracleTaintError, inspect, parse_request

pytestmark = pytest.mark.integration
__all__ = ["stores"]


def stored(writer: ArtifactStore, **overrides: Any) -> dict[str, Any]:
    image = textured(seed=13)
    image[20:24, 30:36] = 1.0
    fields: dict[str, Any] = {
        "artifact_type": "inspection_image",
        "artifact_class": "OPERATIONAL_EVIDENCE",
        "retention_class": "RC-D",
        "content_type": "image/png",
        "format_version": "png/1",
        "logical_owner": "vision-service",
        "producer": {"service": "vision-integration-test", "version": "0.1.0"},
        "classification": "INTERNAL",
        "context": CONTEXT,
        "provenance": {
            "source_artifacts": [],
            "source_refs": ["inspection_request:IR-IT-TAINT"],
        },
    }
    fields.update(overrides)
    return writer.store(encode_png(gray(image)), **fields).to_dict()


@pytest.mark.parametrize(
    "overrides",
    [
        {"classification": "RESTRICTED_ORACLE"},
        {
            "provenance": {
                "source_artifacts": [],
                "source_refs": ["evaluation_run:ER-IT-1"],
            }
        },
    ],
    ids=["oracle-classification", "evaluator-lineage"],
)
def test_really_stored_tainted_image_is_refused(
    stores: tuple[ArtifactStore, ArtifactStore], overrides: dict[str, Any]
) -> None:
    writer, reader = stores
    ref = stored(writer, **overrides)
    assert reader.exists(ArtifactReference.from_dict(ref))
    with pytest.raises(OracleTaintError):
        parse_request(request_for(ref))


class _RegistryView:
    def __init__(self, found: ArtifactReference) -> None:
        self.found = found

    def get(self, artifact_id: str, version: int) -> ArtifactReference | None:
        return self.found


def test_relabelled_oracle_image_is_refused_before_the_real_read(
    stores: tuple[ArtifactStore, ArtifactStore], clock: Any
) -> None:
    writer, reader = stores
    registered = stored(writer, classification="RESTRICTED_ORACLE")
    claimed = copy.deepcopy(registered)
    claimed["classification"] = "INTERNAL"
    guarded = ArtifactStore(
        reader.client,
        registry=cast(Any, _RegistryView(ArtifactReference.from_dict(registered))),
    )
    work = parse_request(request_for(claimed))
    with pytest.raises(OracleTaintError, match="classification"):
        inspect(work, guarded, observation_id=OBSERVATION_ID, clock=clock)
