from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from ai_intelligence.root_cause_assessment import (
    AssessmentError,
    build_assessment,
    failed_source_gap,
    map_inspection_observation,
)

_ROOT = Path(__file__).resolve().parents[3]
_VISION_FIXTURE = (
    _ROOT
    / "services/vision-service/contracts/v1/inspection-observation.defect-candidates.json"
)
_NOW = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)


def _observation(name: str = "inspection-observation.defect-candidates.json"):
    return json.loads((_VISION_FIXTURE.parent / name).read_text(encoding="utf-8"))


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
