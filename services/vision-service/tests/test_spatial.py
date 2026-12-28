"""TEST-VIS-006-001: spatial pattern / cross-component cluster analysis (WP-VIS-006).

Covers the DefectPattern (IC-VIS-004) and DefectCluster (IC-VIS-005) contracts at the
producer boundary, the pattern rules, the no-hallucination cases, cluster linkage
limits (class, similarity, world, time window, distinct components), id stability and
the SpatialPolicyVersion evaluation chain.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cap_contracts.boundary import BoundaryValidator, ContractViolation
from cap_contracts.registry import Registry
from vision_service import spatial
from vision_service.spatial import (
    SpatialInputError,
    SpatialPolicyError,
    analyze,
    cluster,
    load_policy,
)

REPO = Path(__file__).resolve().parents[3]
CONTRACTS = REPO / "services/vision-service/contracts/v1"
POLICY = REPO / "services/vision-service/spatial-policies/vision-sv-spatial/1.0.0.json"
AT = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
T0 = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
CLUSTER_SPOTS = [(0.30, 0.30), (0.34, 0.31), (0.31, 0.35), (0.36, 0.36)]


def _validator(contract_id: str) -> BoundaryValidator:
    registry = Registry.load(REPO / "packages/contracts/registry")
    return BoundaryValidator(registry.get(contract_id), REPO)


PATTERN = _validator("vision.defect-pattern.v1")
CLUSTER = _validator("vision.defect-cluster.v1")
OBSERVATION = _validator("vision.inspection-observation.v1")


@pytest.fixture(scope="module")
def policy() -> spatial.SpatialPolicy:
    return load_policy(POLICY, REPO)


def _defect(
    i: int,
    x: float,
    y: float,
    *,
    label: str | None = "spot",
    w: float = 0.02,
    h: float = 0.02,
    confidence: float | None = 0.9,
    decision: str = "KNOWN_CLASS",
) -> dict[str, Any]:
    return {
        "defect_id": f"D-{i}",
        "open_set_decision": decision,
        "class_label": label,
        "class_confidence": confidence,
        "anomaly_score": 0.1,
        "localization": {
            "kind": "BBOX",
            "frame": "IMAGE_NORMALIZED",
            "x": round(x - w / 2, 4),
            "y": round(y - h / 2, 4),
            "width": w,
            "height": h,
        },
        "mask_artifact": None,
        "area_fraction": None,
    }


def observation(
    component: str,
    defects: list[dict[str, Any]],
    *,
    minute: int = 0,
    world: str = "world-dev-001",
) -> dict[str, Any]:
    base = json.loads(
        (CONTRACTS / "inspection-observation.defect-candidates.json").read_text()
    )
    done = T0 + timedelta(minutes=minute)
    base["observation_id"] = str(
        uuid.uuid5(uuid.NAMESPACE_URL, f"obs/{component}/{minute}")
    )
    base["subject"]["serialized_component_id"] = component
    base["context"]["world_id"] = world
    base["defects"] = defects
    base["outcome"] = "DEFECT_CANDIDATES" if defects else "NO_DEFECT_CANDIDATES"
    base["review_required"] = any(
        d["open_set_decision"] != "KNOWN_CLASS" for d in defects
    )
    base["inference"] = {
        "started_at": (done - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "completed_at": done.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "latency_ms": 1000,
    }
    OBSERVATION.validate(base, role="producer")
    return base


def cluster_obs(
    component: str, minute: int = 0, dx: float = 0.0, **kw: Any
) -> dict[str, Any]:
    return observation(
        component,
        [_defect(i, x + dx, y) for i, (x, y) in enumerate(CLUSTER_SPOTS)],
        minute=minute,
        **kw,
    )


def fixtures(policy: spatial.SpatialPolicy) -> dict[str, Any]:
    """The committed contract fixtures, regenerated."""
    a = analyze(cluster_obs("SC-1001", 0), policy, analyzed_at=AT)
    b = analyze(cluster_obs("SC-1002", 30, dx=0.01), policy, analyzed_at=AT)
    random = analyze(
        observation("SC-1003", [_defect(0, 0.2, 0.8), _defect(1, 0.8, 0.2)], minute=40),
        policy,
        analyzed_at=AT,
    )
    not_evaluated = json.loads(
        (CONTRACTS / "inspection-observation.not-evaluated.json").read_text()
    )
    return {
        "defect-pattern.local-cluster.json": a,
        "defect-pattern.random.json": random,
        "defect-pattern.not-evaluated.json": analyze(
            not_evaluated, policy, analyzed_at=AT
        ),
        "defect-cluster.local-cluster.json": cluster(
            [a, b, random], policy, updated_at=AT
        )[0],
    }


def test_committed_fixtures_are_reproduced_and_valid(
    policy: spatial.SpatialPolicy,
) -> None:
    for name, payload in fixtures(policy).items():
        assert json.loads((CONTRACTS / name).read_text()) == payload, name
        (CLUSTER if name.startswith("defect-cluster") else PATTERN).validate(
            payload, role="consumer"
        )


def test_pattern_classes(policy: spatial.SpatialPolicy) -> None:
    def cls(defects: list[dict[str, Any]]) -> str:
        p = analyze(observation("SC-1", defects), policy, analyzed_at=AT)
        PATTERN.validate(p, role="producer")
        return str(p["pattern_class"])

    spots = [_defect(i, x, y) for i, (x, y) in enumerate(CLUSTER_SPOTS)]
    scratch = _defect(9, 0.7, 0.5, label="scratch", w=0.04, h=0.4)
    ring = _defect(8, 0.5, 0.5, label="ring", w=0.5, h=0.5)
    assert cls([]) == "NO_DEFECT_CANDIDATES"
    assert cls([_defect(0, 0.5, 0.5)]) == "RANDOM"
    assert (
        cls([_defect(0, 0.1, 0.1), _defect(1, 0.9, 0.9), _defect(2, 0.1, 0.9)])
        == "RANDOM"
    )
    assert cls(spots) == "LOCAL_CLUSTER"
    assert cls([ring]) == "RING"
    assert cls([scratch]) == "LINEAR_SCRATCH"
    assert cls([scratch, _defect(0, 0.1, 0.1)]) == "MIXED"
    assert cls([*spots, ring]) == "MIXED"
    unknown = _defect(
        7, 0.5, 0.5, label=None, confidence=None, decision="UNKNOWN_REVIEW_REQUIRED"
    )
    assert cls([*spots, unknown]) == "UNKNOWN_PATTERN"


def test_low_confidence_and_unlocalized_candidates_do_not_form_patterns(
    policy: spatial.SpatialPolicy,
) -> None:
    weak = [
        _defect(i, x, y, confidence=0.01, decision="LOW_CONFIDENCE_REVIEW")
        for i, (x, y) in enumerate(CLUSTER_SPOTS)
    ]
    p = analyze(observation("SC-1", weak), policy, analyzed_at=AT)
    assert p["pattern_class"] == "NO_DEFECT_CANDIDATES"
    assert p["review_required"] is True  # the source observation still asks for review
    assert p["spatial_statistics"]["candidate_count"] == 4
    unlocalized = _defect(0, 0.5, 0.5)
    unlocalized["localization"] = None
    q = analyze(observation("SC-1", [unlocalized]), policy, analyzed_at=AT)
    assert q["pattern_class"] == "NO_DEFECT_CANDIDATES"
    assert q["spatial_statistics"]["unlocalized_count"] == 1
    PATTERN.validate(q, role="producer")


def test_not_evaluated_is_never_no_defect(policy: spatial.SpatialPolicy) -> None:
    obs = json.loads(
        (CONTRACTS / "inspection-observation.not-evaluated.json").read_text()
    )
    p = analyze(obs, policy, analyzed_at=AT)
    assert p["pattern_class"] == "NOT_EVALUATED" and p["review_required"] is True
    forged = copy.deepcopy(p)
    forged["pattern_class"] = "NO_DEFECT_CANDIDATES"
    forged["review_required"] = True
    PATTERN.validate(forged, role="consumer")  # shape-valid, but
    forged["pattern_class"] = "NOT_EVALUATED"
    forged["review_required"] = False
    with pytest.raises(ContractViolation):
        PATTERN.validate(forged, role="consumer")


def test_pattern_id_is_idempotent_and_policy_bound(
    policy: spatial.SpatialPolicy,
) -> None:
    obs = cluster_obs("SC-1")
    a = analyze(obs, policy, analyzed_at=AT)
    b = analyze(obs, policy, analyzed_at=AT + timedelta(hours=1))
    assert a["pattern_id"] == b["pattern_id"]
    other = spatial.SpatialPolicy(**{**policy.__dict__, "version": "1.0.1"})
    assert analyze(obs, other, analyzed_at=AT)["pattern_id"] != a["pattern_id"]
    assert (
        a["analysis_identity"]["source_pipeline_identity"] == obs["pipeline_identity"]
    )


def test_input_must_be_an_observation(policy: spatial.SpatialPolicy) -> None:
    obs = cluster_obs("SC-1")
    with pytest.raises(SpatialInputError):
        analyze({**obs, "event_type": "vision.defect-pattern"}, policy, analyzed_at=AT)
    bad = copy.deepcopy(obs)
    del bad["defects"]
    with pytest.raises(SpatialInputError):
        analyze(bad, policy, analyzed_at=AT)
    with pytest.raises(SpatialInputError):
        analyze(obs, policy, analyzed_at=datetime(2026, 1, 1))


def _patterns(
    policy: spatial.SpatialPolicy, *observations: dict[str, Any]
) -> list[dict[str, Any]]:
    return [analyze(o, policy, analyzed_at=AT) for o in observations]


def test_cluster_requires_recurrence_across_distinct_components(
    policy: spatial.SpatialPolicy,
) -> None:
    same_component = _patterns(policy, cluster_obs("SC-1", 0), cluster_obs("SC-1", 5))
    assert cluster(same_component, policy, updated_at=AT) == []
    three = _patterns(
        policy,
        cluster_obs("SC-1", 0),
        cluster_obs("SC-2", 5, dx=0.01),
        cluster_obs("SC-3", 9),
    )
    (c,) = cluster(three, policy, updated_at=AT)
    CLUSTER.validate(c, role="producer")
    assert c["representative_pattern"] == "LOCAL_CLUSTER"
    assert [
        m["serialized_component_id"] for m in c["member_serialized_components"]
    ] == [
        "SC-1",
        "SC-2",
        "SC-3",
    ]
    assert c["member_inspections"] == [
        p["source_observation"]["observation_id"] for p in three
    ]
    assert c["time_window"] == {
        "start": "2026-12-18T08:00:00.000000Z",
        "end": "2026-12-18T08:09:00.000000Z",
    }


def test_cluster_id_is_stable_as_the_cluster_grows(
    policy: spatial.SpatialPolicy,
) -> None:
    two = _patterns(policy, cluster_obs("SC-1", 0), cluster_obs("SC-2", 5))
    grown = [*two, *_patterns(policy, cluster_obs("SC-3", 50))]
    first = cluster(two, policy, updated_at=AT)[0]
    later = cluster(list(reversed(grown)), policy, updated_at=AT + timedelta(hours=1))[
        0
    ]
    assert first["cluster_id"] == later["cluster_id"]
    assert later["spatial_statistics"]["member_count"] == 3


def test_no_pattern_maps_are_never_clustered(policy: spatial.SpatialPolicy) -> None:
    random = [
        observation(f"SC-{i}", [_defect(0, 0.5, 0.5)], minute=i) for i in range(5)
    ]
    empty = [observation(f"SC-E{i}", [], minute=i) for i in range(5)]
    patterns = _patterns(policy, *random, *empty)
    assert {p["pattern_class"] for p in patterns} == {"RANDOM", "NO_DEFECT_CANDIDATES"}
    assert cluster(patterns, policy, updated_at=AT) == []


def test_cluster_splits_on_place_class_world_and_time(
    policy: spatial.SpatialPolicy,
) -> None:
    far = _patterns(policy, cluster_obs("SC-1", 0), cluster_obs("SC-2", 5, dx=0.45))
    assert cluster(far, policy, updated_at=AT) == []
    ring = observation("SC-2", [_defect(0, 0.33, 0.33, label="ring", w=0.1, h=0.1)])
    assert (
        cluster(_patterns(policy, cluster_obs("SC-1"), ring), policy, updated_at=AT)
        == []
    )
    worlds = _patterns(
        policy, cluster_obs("SC-1"), cluster_obs("SC-2", 1, world="world-dev-002")
    )
    assert cluster(worlds, policy, updated_at=AT) == []
    window = policy.time_window_seconds // 60
    late = _patterns(policy, cluster_obs("SC-1", 0), cluster_obs("SC-2", window + 1))
    assert cluster(late, policy, updated_at=AT) == []


def test_cluster_rejects_duplicates_and_foreign_events(
    policy: spatial.SpatialPolicy,
) -> None:
    p = _patterns(policy, cluster_obs("SC-1"))[0]
    with pytest.raises(SpatialInputError):
        cluster([p, p], policy, updated_at=AT)
    with pytest.raises(SpatialInputError):
        cluster(
            [{**p, "event_type": "vision.inspection-observation"}],
            policy,
            updated_at=AT,
        )


def test_cluster_contract_rejects_single_member(policy: spatial.SpatialPolicy) -> None:
    c = json.loads((CONTRACTS / "defect-cluster.local-cluster.json").read_text())
    for field in (
        "member_patterns",
        "member_inspections",
        "member_serialized_components",
    ):
        broken = copy.deepcopy(c)
        broken[field] = broken[field][:1]
        with pytest.raises(ContractViolation):
            CLUSTER.validate(broken, role="consumer")
    broken = copy.deepcopy(c)
    broken["representative_pattern"] = "RANDOM"
    with pytest.raises(ContractViolation):
        CLUSTER.validate(broken, role="consumer")


def test_committed_policy_chain(policy: spatial.SpatialPolicy) -> None:
    assert policy.key == "vision-sv-spatial@1.0.0"
    assert spatial.main([str(REPO)]) == 0


def _policy_copy(tmp_path: Path) -> tuple[Path, Path, dict[str, Any]]:
    repo = tmp_path / "repo"
    for rel in (
        "services/vision-service/datasets",
        "services/vision-service/spatial-policies",
        "evidence/WP-VIS-006",
    ):
        shutil.copytree(REPO / rel, repo / rel)
    path = repo / POLICY.relative_to(REPO)
    return repo, path, json.loads(path.read_text())


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(schema="vision.spatial-policy/v0"),
        lambda r: r["pattern"].update(min_cluster_members=1),
        lambda r: r["pattern"].update(ring_classes=["scratch"]),
        lambda r: r["cluster"].update(min_similarity=0.5),  # differs from evaluated
        lambda r: r["selection"].update(partition="FINAL_TEST"),
        lambda r: r["evaluation"].update(sha256="0" * 64),
        lambda r: r.pop("cluster"),
    ],
)
def test_policy_chain_fails_closed(tmp_path: Path, mutate: Any) -> None:
    repo, path, record = _policy_copy(tmp_path)
    mutate(record)
    path.write_text(json.dumps(record))
    with pytest.raises(SpatialPolicyError):
        load_policy(path, repo)


def test_policy_rejects_tampered_report(tmp_path: Path) -> None:
    repo, path, record = _policy_copy(tmp_path)
    report_path = repo / record["evaluation"]["path"]
    report = json.loads(report_path.read_text())
    report["spatial_policy"]["cluster"]["min_similarity"] = 0.5
    report_path.write_text(json.dumps(report))
    record["evaluation"]["sha256"] = hashlib.sha256(
        report_path.read_bytes()
    ).hexdigest()
    record["cluster"]["min_similarity"] = 0.85
    path.write_text(json.dumps(record))
    with pytest.raises(SpatialPolicyError, match="different parameters"):
        load_policy(path, repo)
