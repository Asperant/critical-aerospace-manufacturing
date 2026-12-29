from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from ai_intelligence.orchestrator import AgentState
from ai_intelligence.rca_composition import (
    RCA_ALLOWED_TOOL_IDS,
    RCA_PHASES,
    rca_task_policy,
)
from ai_intelligence.root_cause_assessment import (
    AssessmentError,
    build_assessment,
    failed_source_gap,
    map_inspection_observation,
)
from cap_artifacts import ArtifactReference
from jsonschema import Draft202012Validator, FormatChecker
from PIL import Image
from vision_service import inspect, parse_request

_ROOT = Path(__file__).resolve().parents[3]
_VISION_FIXTURE = (
    _ROOT
    / "services/vision-service/contracts/v1/inspection-observation.defect-candidates.json"
)
_NOW = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)


def test_server_rca_policy_binds_v2_contract_counter_evidence_and_read_tools() -> None:
    policy = rca_task_policy(_ROOT)

    assert policy.task_type == "ROOT_CAUSE_ANALYSIS"
    assert policy.phases == RCA_PHASES
    assert policy.require_counter_evidence is True
    assert policy.required_tool_phases == frozenset(
        {AgentState.EVIDENCE_GATHERING, AgentState.COUNTER_EVIDENCE_SEARCH}
    )
    assert policy.output_schema["$id"] == "urn:cap:ai:root-cause-assessment:v2"
    assert "ai.recovery.propose" not in RCA_ALLOWED_TOOL_IDS
    assert "core.order.read" in RCA_ALLOWED_TOOL_IDS
    assert "sim.recovery.counterfactual" in RCA_ALLOWED_TOOL_IDS


def _observation(name: str = "inspection-observation.defect-candidates.json"):
    return json.loads((_VISION_FIXTURE.parent / name).read_text(encoding="utf-8"))


def _v2_invocation_fixture() -> dict[str, Any]:
    return json.loads(
        (
            _ROOT
            / "services/ai-intelligence/contracts/v2/ai.rca-invocation.synthetic.v2.json"
        ).read_text(encoding="utf-8")
    )


def test_v2_synthetic_rca_invocation_is_strictly_valid() -> None:
    schema = json.loads(
        (
            _ROOT
            / "services/ai-intelligence/contracts/v2/ai.rca-invocation.v2.schema.json"
        ).read_text(encoding="utf-8")
    )
    validator = Draft202012Validator(schema, format_checker=FormatChecker())

    assert list(validator.iter_errors(_v2_invocation_fixture())) == []


def test_v2_rejects_caller_asserted_evidence_and_policy_fields() -> None:
    schema = json.loads(
        (
            _ROOT
            / "services/ai-intelligence/contracts/v2/ai.rca-invocation.v2.schema.json"
        ).read_text(encoding="utf-8")
    )
    fixture = _v2_invocation_fixture()
    fixture["input_context"]["evidence"] = [{"evidence_id": "caller-invented"}]
    fixture["input_context"]["allowed_tools"] = ["sim.recovery.counterfactual"]
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = list(validator.iter_errors(fixture))

    assert len(errors) == 1
    assert "allowed_tools" in errors[0].message
    assert "evidence" in errors[0].message


def test_v1_invocation_schema_remains_bound_to_its_existing_registry_digest() -> None:
    registry = json.loads(
        (
            _ROOT / "packages/contracts/registry/ai.application-invocation.v1.json"
        ).read_text(encoding="utf-8")
    )
    schema_path = _ROOT / registry["input_schema"]["path"]

    assert (
        hashlib.sha256(schema_path.read_bytes()).hexdigest()
        == registry["input_schema"]["sha256"]
    )


def test_vision_observation_becomes_provenance_bound_evidence() -> None:
    observation = _observation()
    evidence, gap = map_inspection_observation(
        observation, expected_world_id="world-dev-001"
    )

    assert gap is None
    assert evidence is not None
    assert evidence["evidence_id"] == observation["observation_id"]
    assert evidence["source_revision"] == observation["inspection_run_id"]
    assert evidence["source_type"] == "VISION_OBSERVATION"
    assert "not a quality disposition or cause" in evidence["summary"]


def test_vision_world_mismatch_and_oracle_fields_are_rejected() -> None:
    observation = _observation()
    with pytest.raises(AssessmentError, match="WORLD_MISMATCH"):
        map_inspection_observation(observation, expected_world_id="other-world")

    observation["oracle_label"] = "defect"
    with pytest.raises(AssessmentError, match="CONTRACT_INVALID"):
        map_inspection_observation(observation, expected_world_id="world-dev-001")


def test_not_evaluated_observation_remains_a_gap() -> None:
    observation = _observation("inspection-observation.not-evaluated.json")
    evidence, gap = map_inspection_observation(
        observation, expected_world_id=observation["context"]["world_id"]
    )

    assert evidence is None
    assert gap is not None
    assert gap["status"] == "NOT_EVALUATED"


def test_failed_tool_is_not_encoded_as_negative_evidence() -> None:
    failure = failed_source_gap("VISION_OBSERVATION", "broker unavailable")
    assessment = build_assessment(
        incident_id="incident-1",
        world_id="world-1",
        base_revision="twin-r4",
        evidence=(),
        hypotheses=(),
        evidence_gaps=(failure,),
        assessment_id="72d20380-a167-4cf1-a2ca-4e8ac2f2da5a",
        created_at=_NOW,
    )

    assert assessment["status"] == "INSUFFICIENT_EVIDENCE"
    assert assessment["hypotheses"] == []
    assert assessment["evidence"] == []
    assert assessment["evidence_gaps"][0]["status"] == "FAILED"


_ARTIFACT_EXAMPLE = (
    _ROOT / "packages/artifacts/src/cap_artifacts/schemas/artifact-reference.json"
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
    evidence, gap = map_inspection_observation(observation, expected_world_id=_WORLD_ID)
    assert gap is None
    assert evidence is not None
    assert evidence["evidence_id"] == observation["observation_id"]
    assert evidence["source_revision"] == observation["inspection_run_id"]
    assert evidence["world_id"] == _WORLD_ID
    assert "not a quality disposition or cause" in evidence["summary"]


def test_assessment_rejects_fabricated_evidence_references() -> None:
    evidence, _ = map_inspection_observation(
        _observation(), expected_world_id="world-dev-001"
    )
    assert evidence is not None
    with pytest.raises(AssessmentError, match="EVIDENCE_REFERENCE_UNKNOWN"):
        build_assessment(
            incident_id="incident-1",
            world_id="world-dev-001",
            base_revision="twin-r4",
            evidence=(evidence,),
            hypotheses=(
                {
                    "hypothesis_id": "H-1",
                    "rank": 1,
                    "statement": "A possible process issue",
                    "supporting_evidence_ids": ["invented-evidence"],
                    "counter_evidence_ids": [],
                    "confidence_context": "LOW",
                    "alternatives": [],
                },
            ),
            created_at=_NOW,
        )


def test_assessment_is_bound_to_exact_evidence_and_separates_conflict() -> None:
    observation, _ = map_inspection_observation(
        _observation(), expected_world_id="world-dev-001"
    )
    assert observation is not None
    second = dict(observation)
    second.update(
        evidence_id="core-revision-7",
        source_type="CORE_FACT",
        source_reference="core:lot/L-REENTRANT-2",
        source_revision="lot-r7",
        summary="Core reports the canonical lot revision as lot-r7.",
    )
    result = build_assessment(
        incident_id="incident-1",
        world_id="world-dev-001",
        base_revision="twin-r4",
        evidence=(observation, second),
        hypotheses=(
            {
                "hypothesis_id": "H-1",
                "rank": 1,
                "statement": "The anomaly may relate to a process condition.",
                "supporting_evidence_ids": [observation["evidence_id"]],
                "counter_evidence_ids": [second["evidence_id"]],
                "confidence_context": "LOW",
                "alternatives": ["Inspection input variation"],
            },
        ),
        conflicts=(
            {
                "conflict_id": "C-1",
                "evidence_ids": [observation["evidence_id"], second["evidence_id"]],
                "description": "The observation and canonical revision refer to different cuts.",
            },
        ),
        assessment_id="72d20380-a167-4cf1-a2ca-4e8ac2f2da5a",
        created_at=_NOW,
    )

    assert result["status"] == "ASSESSMENT_READY"
    assert result["evidence_set_sha256"]
    assert [item["rank"] for item in result["hypotheses"]] == [1]
    assert result["conflicts"][0]["evidence_ids"]


def test_seal_assessment_evidence_digests_computes_server_hashes() -> None:
    from ai_intelligence.root_cause_assessment import (
        seal_assessment_evidence_digests,
        validate_persisted_assessment_binding,
    )

    evidence, _ = map_inspection_observation(
        _observation(), expected_world_id="world-dev-001"
    )
    assert evidence is not None
    valid = build_assessment(
        incident_id="incident-1",
        world_id="world-dev-001",
        base_revision="twin-r4",
        evidence=(evidence,),
        hypotheses=(),
        assessment_id="72d20380-a167-4cf1-a2ca-4e8ac2f2da5a",
        created_at=_NOW,
    )
    tampered = {**valid, "evidence_set_sha256": "0" * 64}
    with pytest.raises(AssessmentError, match="ROOT_CAUSE_ASSESSMENT_DIGEST_MISMATCH"):
        validate_persisted_assessment_binding(
            tampered, expected_world_id="world-dev-001"
        )
    sealed = seal_assessment_evidence_digests(tampered)
    assert sealed["evidence_set_sha256"] == valid["evidence_set_sha256"]
    validate_persisted_assessment_binding(sealed, expected_world_id="world-dev-001")
