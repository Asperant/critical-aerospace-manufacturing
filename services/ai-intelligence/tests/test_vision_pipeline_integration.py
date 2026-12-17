"""Contract integration from the real Vision pipeline into RCA evidence mapping.

The image is generated deterministically in the test. This verifies payload and
provenance wiring only; it is not Vision accuracy or manufacturing evidence.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
from ai_intelligence.root_cause_assessment import map_inspection_observation
from cap_artifacts import ArtifactReference
from PIL import Image
from vision_service import inspect, parse_request

_ROOT = Path(__file__).resolve().parents[3]
_ARTIFACT_EXAMPLE = (
    _ROOT
    / "packages/artifacts/src/cap_artifacts/schemas/artifact-reference.json"
)
_WORLD_ID = "world-ai-vision-integration"


class _MemoryArtifactReader:
    def __init__(self, ref: ArtifactReference, content: bytes) -> None:
        self._ref = ref
        self._content = content

    def current(self, ref: ArtifactReference) -> ArtifactReference:
        assert ref == self._ref
        return self._ref

    def read(self, ref: ArtifactReference) -> bytes:
        assert ref == self._ref
        return self._content


def _image_with_local_anomaly() -> bytes:
    rng = np.random.default_rng(7)
    pixels = np.clip(rng.normal(0.4, 0.03, (64, 64)), 0.0, 1.0)
    pixels[30:33, 20:26] = 1.0
    encoded = np.round(pixels * 255.0).astype(np.uint8)
    stream = BytesIO()
    Image.fromarray(encoded, mode="L").save(stream, format="PNG")
    return stream.getvalue()


def test_vision_pipeline_observation_becomes_bound_rca_evidence() -> None:
    content = _image_with_local_anomaly()
    ref_doc: dict[str, Any] = json.loads(_ARTIFACT_EXAMPLE.read_text("utf-8"))
    ref_doc["size_bytes"] = len(content)
    ref_doc["checksum"] = {
        "algorithm": "sha256",
        "value": hashlib.sha256(content).hexdigest(),
    }
    ref_doc["context"] = {
        "world_id": _WORLD_ID,
        "simulation_run_id": "sim-run-ai-vision-integration",
        "branch_id": "PRIMARY",
    }
    ref = ArtifactReference.from_dict(ref_doc)
    work = parse_request(
        {
            "inspection_request_id": "inspection-request-ai-vision-integration",
            "inspection_run_id": "inspection-run-ai-vision-integration",
            "world_id": _WORLD_ID,
            "subject": {
                "lot_id": "lot-ai-vision-integration",
                "lot_revision": "core-lot-r7",
                "serialized_component_id": "component-ai-vision-integration",
                "serialized_component_revision": "core-component-r3",
                "route_visit_id": "visit-final-inspection-2",
            },
            "artifact": ref_doc,
        }
    )
    start = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
    times = iter((start, start + timedelta(milliseconds=250)))
    observation = inspect(
        work,
        _MemoryArtifactReader(ref, content),
        observation_id="42dd2a3e-c4c3-4af6-96c4-93e2c56155dd",
        clock=lambda: next(times),
    )

    assert observation["outcome"] == "DEFECT_CANDIDATES"
    evidence, gap = map_inspection_observation(
        observation, expected_world_id=_WORLD_ID
    )
    assert gap is None
    assert evidence is not None
    assert evidence["evidence_id"] == observation["observation_id"]
    assert evidence["source_revision"] == observation["inspection_run_id"]
    assert evidence["world_id"] == _WORLD_ID
    assert "not a quality disposition or cause" in evidence["summary"]
