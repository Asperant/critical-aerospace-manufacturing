"""Vision-to-RCA contract integration against the real artifact store.

This verifies artifact authentication, inference, immutable observation validation,
and the RCA evidence adapter. The generated image is an interface test input and
is not model-performance evidence.
"""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime, timedelta
from io import BytesIO
from uuid import uuid4

import numpy as np
import pytest
from ai_intelligence.root_cause_assessment import (
    build_assessment_v2,
    map_inspection_observation,
    validate_persisted_assessment_binding,
)
from cap_artifacts import ArtifactStore, S3Client, StoreConfig
from PIL import Image
from vision_service import inspect, parse_request

pytestmark = pytest.mark.integration


def _client(role: str) -> S3Client:
    if not os.environ.get("CAP_S3_ENDPOINT"):
        pytest.fail("CAP_S3_ENDPOINT is required for live Vision-to-RCA integration")
    return S3Client(StoreConfig.from_env(role=role))


def _image() -> bytes:
    pixels = np.random.default_rng(7).normal(0.4, 0.03, (64, 64))
    pixels = np.clip(pixels, 0.0, 1.0)
    pixels[30:33, 20:26] = 1.0
    stream = BytesIO()
    Image.fromarray(np.round(pixels * 255.0).astype(np.uint8), mode="L").save(
        stream, format="PNG"
    )
    return stream.getvalue()


def test_live_vision_observation_is_bound_as_rca_evidence() -> None:
    admin = _client("admin")
    try:
        ArtifactStore(admin).ensure_buckets()
    finally:
        admin.close()

    writer_client, reader_client = _client("writer"), _client("reader")
    try:
        writer, reader = ArtifactStore(writer_client), ArtifactStore(reader_client)
        content = _image()
        run_id = f"sim-run-{uuid4()}"
        world_id = f"world-{uuid4()}"
        stored = writer.store(
            content,
            artifact_type="inspection_image",
            artifact_class="OPERATIONAL_EVIDENCE",
            retention_class="RC-B",
            content_type="image/png",
            format_version="png/1",
            logical_owner="vision-service",
            producer={"service": "ai-vision-rca-integration", "version": "0.1.0"},
            classification="INTERNAL",
            context={
                "world_id": world_id,
                "simulation_run_id": run_id,
                "branch_id": "PRIMARY",
            },
            provenance={
                "source_artifacts": [],
                "source_refs": [f"inspection_request:{uuid4()}"],
            },
        )
        artifact = stored.to_dict()
        request = parse_request(
            {
                "inspection_request_id": f"inspection-request-{uuid4()}",
                "inspection_run_id": f"inspection-run-{uuid4()}",
                "world_id": world_id,
                "subject": {
                    "lot_id": f"lot-{uuid4()}",
                    "lot_revision": "core-lot-r1",
                    "serialized_component_id": f"component-{uuid4()}",
                    "serialized_component_revision": "core-component-r1",
                    "route_visit_id": "visit-final-inspection",
                },
                "artifact": artifact,
            }
        )
        start = datetime.now(UTC)
        times = iter((start, start + timedelta(milliseconds=25)))
        observation = inspect(
            request,
            reader,
            observation_id=str(uuid4()),
            clock=lambda: next(times),
        )

        assert (
            observation["source_artifact"]["checksum"]["value"]
            == hashlib.sha256(content).hexdigest()
        )
        evidence, gap = map_inspection_observation(
            observation, expected_world_id=world_id
        )
        assert gap is None
        assert evidence is not None
        assert evidence["evidence_id"] == observation["observation_id"]
        assert evidence["source_revision"] == observation["inspection_run_id"]
        assert evidence["world_id"] == world_id
        assert "not a quality disposition or cause" in evidence["summary"]

        assessment = build_assessment_v2(
            incident_id=request.inspection_request_id,
            world_id=world_id,
            base_revision=observation["inspection_run_id"],
            evidence=(evidence,),
            hypotheses=(),
            evidence_gaps=(
                {
                    "source_type": "CORE_FACT",
                    "status": "UNAVAILABLE",
                    "reason": "No corroborating process or genealogy evidence was supplied.",
                },
            ),
            created_at=start + timedelta(milliseconds=25),
        )
        validate_persisted_assessment_binding(assessment, expected_world_id=world_id)
        assert assessment["contract_version"] == "ai.root-cause-assessment.v2"
        assert assessment["status"] == "INSUFFICIENT_EVIDENCE"
        assert assessment["evidence"][0]["evidence_id"] == observation["observation_id"]
        assert assessment["hypotheses"] == []
        assert assessment["evidence_gaps"][0]["status"] == "UNAVAILABLE"
    finally:
        writer_client.close()
        reader_client.close()
