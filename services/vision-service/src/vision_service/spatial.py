"""SerializedComponent spatial pattern and cross-component cluster analysis (WP-VIS-006; FR-VIS-010).

02 SerializedComponent Spatial Pattern Intelligence lane::

    ComponentInspectionMap -> spatial representation -> pattern classification
    -> embedding -> similarity / clustering -> DefectPattern / DefectCluster

``analyze`` turns one InspectionObservation (one inspected view of one serialized
component) into a ``vision.defect-pattern.v1`` payload (IC-VIS-004): the localized
defect candidates form the component inspection map in the observation's
IMAGE_NORMALIZED frame; candidate centres are grouped into spatial components and the
map is classified into a pattern class. Multi-view registration onto a component
model is not part of v1: a DefectPattern describes exactly one view.

``cluster`` groups DefectPatterns of *different* serialized components that show the
same structured pattern at a similar place within a time window into
``vision.defect-cluster.v1`` payloads (IC-VIS-005), the first-class artifact for
Vision -> RCA evidence. RANDOM, NO_DEFECT_CANDIDATES and NOT_EVALUATED patterns are
never clustered: the lane must not invent structure where none was perceived (02,
VIS-E5).

Pattern classes (v1; 02 marks the taxonomy as non-final):

| class | perceived map |
|---|---|
| NO_DEFECT_CANDIDATES | no localized candidate |
| RANDOM | isolated point-like candidates without a structured component |
| LOCAL_CLUSTER | >= ``min_cluster_members`` point-like candidates linked within ``cluster_link_distance`` |
| RING | ring-class candidate(s) only |
| LINEAR_SCRATCH | linear-class candidate(s) only |
| MIXED | two or more structured components, or one with more than ``max_isolated_in_pure`` isolated candidates |
| UNKNOWN_PATTERN | any UNKNOWN_REVIEW_REQUIRED candidate (open-set; routed to review) |
| NOT_EVALUATED | the observation could not be evaluated |

Everything here reads Vision perception outputs only. Scenario/generator ground truth
binds to these classes on the evaluator side (``training/patterns.py``), never here.
Outputs are observation facts: no excursion, hold, disposition or root cause.

A SpatialPolicyVersion (``vision.spatial-policy/v1``) holds every parameter, the
CALIBRATION partition it was selected on and the pinned FINAL_TEST evaluation report
that applied it unchanged; ``load_policy`` checks that chain.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from vision_service.splits import SplitGovernanceError, load_splits

ANALYZER_VERSION = "vision-spatial-pattern/1"
FRAME = "IMAGE_NORMALIZED_SINGLE_VIEW"
EMBEDDING_METHOD = "occupancy-grid-8x8+class-mix/v1"
GRID = 8
POLICY_SCHEMA = "vision.spatial-policy/v1"
POLICY_DIR = "services/vision-service/spatial-policies"
NAMESPACE = uuid.UUID("6f0e1c1a-3a5e-5d7e-9a35-0c1d5e6b7a01")

NO_DEFECT_CANDIDATES = "NO_DEFECT_CANDIDATES"
RANDOM = "RANDOM"
LOCAL_CLUSTER = "LOCAL_CLUSTER"
RING = "RING"
LINEAR_SCRATCH = "LINEAR_SCRATCH"
MIXED = "MIXED"
UNKNOWN_PATTERN = "UNKNOWN_PATTERN"
NOT_EVALUATED = "NOT_EVALUATED"
PATTERN_CLASSES = (
    NO_DEFECT_CANDIDATES,
    RANDOM,
    LOCAL_CLUSTER,
    RING,
    LINEAR_SCRATCH,
    MIXED,
    UNKNOWN_PATTERN,
    NOT_EVALUATED,
)
STRUCTURED = frozenset({LOCAL_CLUSTER, RING, LINEAR_SCRATCH, MIXED})
CLUSTERABLE = STRUCTURED | {UNKNOWN_PATTERN}
# Component kinds inside one map; ISOLATED is a point-like candidate in no cluster.
ISOLATED = "ISOLATED"
UNKNOWN = "UNKNOWN"
MIX_KINDS = ("POINT", "LINEAR", "RING", "UNKNOWN")

POLICY_FIELDS = frozenset(
    {
        "schema",
        "policy_id",
        "version",
        "analyzer_version",
        "pattern",
        "cluster",
        "selection",
        "evaluation",
    }
)
PATTERN_FIELDS = frozenset(
    {
        "min_candidate_confidence",
        "cluster_link_distance",
        "min_cluster_members",
        "max_isolated_in_pure",
        "linear_classes",
        "ring_classes",
    }
)
CLUSTER_FIELDS = frozenset({"min_similarity", "min_components", "time_window_seconds"})
_VERSION = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_LABEL = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


class SpatialPolicyError(ValueError):
    """A spatial policy record is invalid or its evaluation chain is broken."""


class SpatialInputError(ValueError):
    """An input observation or pattern cannot be analyzed; names fields only."""


@dataclass(frozen=True)
class SpatialPolicy:
    policy_id: str
    version: str
    min_candidate_confidence: float
    cluster_link_distance: float
    min_cluster_members: int
    max_isolated_in_pure: int
    linear_classes: frozenset[str]
    ring_classes: frozenset[str]
    min_similarity: float
    min_components: int
    time_window_seconds: int

    @property
    def key(self) -> str:
        return f"{self.policy_id}@{self.version}"


@dataclass(frozen=True)
class _Point:
    defect_id: str
    kind: str  # POINT, LINEAR, RING, UNKNOWN
    x: float
    y: float
    box: tuple[float, float, float, float]


# ---------------------------------------------------------------- pattern analysis


def _instant(value: datetime) -> str:
    if value.tzinfo is None:
        raise SpatialInputError("analyzed_at: timezone-aware instant required")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _parse_instant(value: object, what: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise SpatialInputError(f"{what}: UTC instant required")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise SpatialInputError(f"{what}: UTC instant required") from None


def _field(record: Mapping[str, Any], name: str) -> Any:
    if name not in record:
        raise SpatialInputError(f"{name}: required")
    return record[name]


def _kind(defect: Mapping[str, Any], policy: SpatialPolicy) -> str:
    label = defect.get("class_label")
    if defect.get("open_set_decision") == "UNKNOWN_REVIEW_REQUIRED" or label is None:
        return "UNKNOWN"
    if label in policy.linear_classes:
        return "LINEAR"
    if label in policy.ring_classes:
        return "RING"
    return "POINT"


def _points(
    defects: Sequence[Mapping[str, Any]], policy: SpatialPolicy
) -> tuple[list[_Point], int]:
    """Localized candidates kept by the confidence floor, and the dropped count."""
    points: list[_Point] = []
    unlocalized = 0
    for defect in defects:
        confidence = defect.get("class_confidence")
        if confidence is not None and confidence < policy.min_candidate_confidence:
            continue
        loc = defect.get("localization")
        if loc is None:
            unlocalized += 1
            continue
        x0, y0 = float(loc["x"]), float(loc["y"])
        x1, y1 = min(1.0, x0 + float(loc["width"])), min(1.0, y0 + float(loc["height"]))
        points.append(
            _Point(
                str(_field(defect, "defect_id")),
                _kind(defect, policy),
                (x0 + x1) / 2,
                (y0 + y1) / 2,
                (x0, y0, x1, y1),
            )
        )
    return points, unlocalized


def _link_components(points: Sequence[_Point], distance: float) -> list[list[int]]:
    """Single-linkage groups of point indices (centres within ``distance``)."""
    parent = list(range(len(points)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(points)):
        for j in range(i + 1, len(points)):
            if (
                math.hypot(points[i].x - points[j].x, points[i].y - points[j].y)
                <= distance
            ):
                parent[find(j)] = find(i)
    groups: dict[int, list[int]] = {}
    for i in range(len(points)):
        groups.setdefault(find(i), []).append(i)
    return sorted(groups.values(), key=lambda g: g[0])


def _components(
    points: Sequence[_Point], policy: SpatialPolicy
) -> list[tuple[str, list[_Point]]]:
    by_kind: dict[str, list[_Point]] = {k: [] for k in MIX_KINDS}
    for p in points:
        by_kind[p.kind].append(p)
    out: list[tuple[str, list[_Point]]] = []
    if by_kind["UNKNOWN"]:
        out.append((UNKNOWN, by_kind["UNKNOWN"]))
    if by_kind["RING"]:
        out.append((RING, by_kind["RING"]))
    if by_kind["LINEAR"]:
        out.append((LINEAR_SCRATCH, by_kind["LINEAR"]))
    spots = by_kind["POINT"]
    for group in _link_components(spots, policy.cluster_link_distance):
        members = [spots[i] for i in group]
        if len(members) >= policy.min_cluster_members:
            out.append((LOCAL_CLUSTER, members))
        else:
            out.extend((ISOLATED, [m]) for m in members)
    return out


def classify(
    components: Sequence[tuple[str, Sequence[_Point]]], policy: SpatialPolicy
) -> str:
    kinds = [k for k, _ in components]
    if not kinds:
        return NO_DEFECT_CANDIDATES
    if UNKNOWN in kinds:
        return UNKNOWN_PATTERN
    structured = [k for k in kinds if k != ISOLATED]
    isolated = len(kinds) - len(structured)
    if not structured:
        return RANDOM
    if len(structured) == 1 and isolated <= policy.max_isolated_in_pure:
        return structured[0]
    return MIXED


def embed(points: Sequence[_Point]) -> list[float] | None:
    """Unit vector: L2-normalized 8x8 box-coverage grid and class mix, weighted 1:1.

    Cosine similarity of two embeddings is the mean of the grid cosine (where) and the
    class-mix cosine (what). Deterministic; no learned weights.
    """
    if not points:
        return None
    grid = [0.0] * (GRID * GRID)
    for p in points:
        x0, y0, x1, y1 = p.box
        for row in range(GRID):
            oy = max(0.0, min(y1, (row + 1) / GRID) - max(y0, row / GRID))
            if oy <= 0:
                continue
            for col in range(GRID):
                ox = max(0.0, min(x1, (col + 1) / GRID) - max(x0, col / GRID))
                grid[row * GRID + col] += ox * oy * GRID * GRID
    mix = [float(sum(p.kind == k for p in points)) for k in MIX_KINDS]

    def unit(v: list[float]) -> list[float]:
        n = math.sqrt(sum(a * a for a in v))
        return [a / n for a in v] if n > 0 else v

    w = math.sqrt(0.5)
    return [round(w * a, 6) for a in unit(grid) + unit(mix)]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)


def _statistics(
    points: Sequence[_Point], candidates: int, unlocalized: int
) -> dict[str, Any]:
    if not points:
        return {
            "candidate_count": candidates,
            "analyzed_count": 0,
            "unlocalized_count": unlocalized,
            "unknown_count": 0,
            "centroid": None,
            "mean_radius": None,
            "dispersion": None,
            "extent": None,
        }
    cx = sum(p.x for p in points) / len(points)
    cy = sum(p.y for p in points) / len(points)
    return {
        "candidate_count": candidates,
        "analyzed_count": len(points),
        "unlocalized_count": unlocalized,
        "unknown_count": sum(p.kind == "UNKNOWN" for p in points),
        "centroid": {"x": round(cx, 6), "y": round(cy, 6)},
        "mean_radius": round(
            sum(math.hypot(p.x - 0.5, p.y - 0.5) for p in points) / len(points), 6
        ),
        "dispersion": round(
            math.sqrt(
                sum((p.x - cx) ** 2 + (p.y - cy) ** 2 for p in points) / len(points)
            ),
            6,
        ),
        "extent": {
            "x0": round(min(p.box[0] for p in points), 6),
            "y0": round(min(p.box[1] for p in points), 6),
            "x1": round(max(p.box[2] for p in points), 6),
            "y1": round(max(p.box[3] for p in points), 6),
        },
    }


def _pattern_id(observation_id: str, policy: SpatialPolicy) -> str:
    return str(
        uuid.uuid5(NAMESPACE, f"{ANALYZER_VERSION}|{policy.key}|{observation_id}")
    )


def analyze(
    observation: Mapping[str, Any], policy: SpatialPolicy, *, analyzed_at: datetime
) -> dict[str, Any]:
    """One InspectionObservation v1 payload -> one DefectPattern v1 payload.

    The observation must already have passed the consumer boundary of
    ``vision.inspection-observation.v1``. The pattern id is derived from the
    observation id and policy, so re-analysis is idempotent.
    """
    if observation.get("event_type") != "vision.inspection-observation":
        raise SpatialInputError("event_type: InspectionObservation v1 required")
    observation_id = str(_field(observation, "observation_id"))
    outcome = _field(observation, "outcome")
    defects = cast(list[Mapping[str, Any]], _field(observation, "defects"))
    data_quality = cast(Mapping[str, Any], _field(observation, "data_quality"))
    inference = cast(Mapping[str, Any], _field(observation, "inference"))
    observed_at = _parse_instant(
        inference.get("completed_at"), "inference.completed_at"
    )
    if outcome == "NOT_EVALUATED":
        points, unlocalized, components = [], 0, []
        pattern_class = NOT_EVALUATED
    else:
        points, unlocalized = _points(defects, policy)
        components = _components(points, policy)
        pattern_class = classify(components, policy)
    review = bool(observation.get("review_required")) or pattern_class in {
        UNKNOWN_PATTERN,
        NOT_EVALUATED,
    }
    return {
        "event_type": "vision.defect-pattern",
        "schema_version": 1,
        "pattern_id": _pattern_id(observation_id, policy),
        "subject": dict(cast(Mapping[str, Any], _field(observation, "subject"))),
        "context": dict(cast(Mapping[str, Any], _field(observation, "context"))),
        "source_observation": {
            "observation_id": observation_id,
            "inspection_run_id": str(_field(observation, "inspection_run_id")),
            "source_artifact": dict(
                cast(Mapping[str, Any], _field(observation, "source_artifact"))
            ),
            "outcome": outcome,
            "data_quality_status": data_quality.get("status"),
        },
        "frame": FRAME,
        "pattern_class": pattern_class,
        "review_required": review,
        "components": [
            {
                "kind": kind,
                "defect_ids": [m.defect_id for m in members],
                "centroid": {
                    "x": round(sum(m.x for m in members) / len(members), 6),
                    "y": round(sum(m.y for m in members) / len(members), 6),
                },
            }
            for kind, members in components
        ],
        "spatial_statistics": _statistics(points, len(defects), unlocalized),
        "embedding": None
        if not points
        else {
            "method": EMBEDDING_METHOD,
            "dimension": GRID * GRID + 4,
            "vector": embed(points),
        },
        "observed_at": _instant(observed_at),
        "analysis_identity": {
            "analyzer_version": ANALYZER_VERSION,
            "spatial_policy_version": policy.key,
            "source_pipeline_identity": dict(
                cast(Mapping[str, Any], _field(observation, "pipeline_identity"))
            ),
        },
        "analyzed_at": _instant(analyzed_at),
    }


# ------------------------------------------------------------- cross-component clusters


def _cluster_id(world_id: str, seed_pattern_id: str, policy: SpatialPolicy) -> str:
    return str(
        uuid.uuid5(
            NAMESPACE,
            f"{ANALYZER_VERSION}|cluster|{policy.key}|{world_id}|{seed_pattern_id}",
        )
    )


def cluster(
    patterns: Iterable[Mapping[str, Any]],
    policy: SpatialPolicy,
    *,
    updated_at: datetime,
) -> list[dict[str, Any]]:
    """DefectPattern v1 payloads -> current DefectCluster v1 snapshots.

    Two patterns link when they share world, pattern class (clusterable classes only),
    their observations lie within ``time_window_seconds`` and their embeddings have
    cosine >= ``min_similarity``. Linked groups (single linkage) covering at least
    ``min_components`` distinct serialized components become clusters. The cluster id
    derives from the earliest member, so a growing cluster keeps its identity; each
    payload is the full current membership.
    """
    rows: list[tuple[datetime, Mapping[str, Any]]] = []
    seen: set[str] = set()
    for p in patterns:
        if p.get("event_type") != "vision.defect-pattern":
            raise SpatialInputError("event_type: DefectPattern v1 required")
        pid = str(_field(p, "pattern_id"))
        if pid in seen:
            raise SpatialInputError("pattern_id: duplicate")
        seen.add(pid)
        if p.get("pattern_class") not in CLUSTERABLE or p.get("embedding") is None:
            continue
        rows.append((_parse_instant(p.get("observed_at"), "observed_at"), p))
    rows.sort(key=lambda r: (r[0], str(r[1]["pattern_id"])))
    parent = list(range(len(rows)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    vectors = [cast(list[float], r[1]["embedding"]["vector"]) for r in rows]
    for i, (ti, pi) in enumerate(rows):
        for j in range(i + 1, len(rows)):
            tj, pj = rows[j]
            if (tj - ti).total_seconds() > policy.time_window_seconds:
                break
            if (
                pi["context"]["world_id"] == pj["context"]["world_id"]
                and pi["pattern_class"] == pj["pattern_class"]
                and cosine(vectors[i], vectors[j]) >= policy.min_similarity
            ):
                parent[find(j)] = find(i)
    groups: dict[int, list[int]] = {}
    for i in range(len(rows)):
        groups.setdefault(find(i), []).append(i)
    out: list[dict[str, Any]] = []
    for members in sorted(groups.values(), key=lambda g: g[0]):
        member_rows = [rows[i][1] for i in members]
        components = {str(m["subject"]["serialized_component_id"]) for m in member_rows}
        if len(components) < policy.min_components:
            continue
        out.append(
            _cluster_payload(
                member_rows,
                [vectors[i] for i in members],
                [rows[i][0] for i in members],
                policy,
                updated_at,
            )
        )
    return out


def _cluster_payload(
    members: Sequence[Mapping[str, Any]],
    vectors: Sequence[Sequence[float]],
    times: Sequence[datetime],
    policy: SpatialPolicy,
    updated_at: datetime,
) -> dict[str, Any]:
    dim = len(vectors[0])
    mean = [sum(v[k] for v in vectors) / len(vectors) for k in range(dim)]
    norm = math.sqrt(sum(a * a for a in mean)) or 1.0
    centroid_vector = [round(a / norm, 6) for a in mean]
    sims = [cosine(v, centroid_vector) for v in vectors]
    centres = [
        m["spatial_statistics"]["centroid"]
        for m in members
        if m["spatial_statistics"]["centroid"]
    ]
    cx = sum(c["x"] for c in centres) / len(centres)
    cy = sum(c["y"] for c in centres) / len(centres)
    spread = math.sqrt(
        sum((c["x"] - cx) ** 2 + (c["y"] - cy) ** 2 for c in centres) / len(centres)
    )
    components: dict[str, dict[str, str]] = {}
    for m in members:
        s = m["subject"]
        components.setdefault(
            str(s["serialized_component_id"]),
            {
                "serialized_component_id": str(s["serialized_component_id"]),
                "lot_id": str(s["lot_id"]),
            },
        )
    pipelines: list[dict[str, Any]] = []
    for m in members:
        ident = dict(m["analysis_identity"]["source_pipeline_identity"])
        if ident not in pipelines:
            pipelines.append(ident)
    world = str(members[0]["context"]["world_id"])
    return {
        "event_type": "vision.defect-cluster",
        "schema_version": 1,
        "cluster_id": _cluster_id(world, str(members[0]["pattern_id"]), policy),
        "world_id": world,
        "representative_pattern": str(members[0]["pattern_class"]),
        "member_patterns": [str(m["pattern_id"]) for m in members],
        "member_inspections": [
            str(m["source_observation"]["observation_id"]) for m in members
        ],
        "member_serialized_components": [components[k] for k in sorted(components)],
        "embedding_centroid": {
            "method": EMBEDDING_METHOD,
            "dimension": dim,
            "vector": centroid_vector,
        },
        "spatial_statistics": {
            "member_count": len(members),
            "component_count": len(components),
            "centroid": {"x": round(cx, 6), "y": round(cy, 6)},
            "centroid_spread": round(spread, 6),
            "min_similarity_to_centroid": round(min(sims), 6),
            "mean_similarity_to_centroid": round(sum(sims) / len(sims), 6),
        },
        "time_window": {"start": _instant(min(times)), "end": _instant(max(times))},
        "review_required": any(bool(m["review_required"]) for m in members),
        "analysis_identity": {
            "analyzer_version": ANALYZER_VERSION,
            "spatial_policy_version": policy.key,
            "source_pipeline_identities": pipelines,
        },
        "updated_at": _instant(updated_at),
    }


# ---------------------------------------------------------------- policy records


def _fail(message: str) -> SpatialPolicyError:
    return SpatialPolicyError(message)


def _obj(value: object, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(f"{what}: object required")
    return cast(dict[str, Any], value)


def _number(value: object, what: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _fail(f"{what}: number required")
    if not lo <= float(value) <= hi:
        raise _fail(f"{what}: out of range")
    return float(value)


def _integer(value: object, what: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise _fail(f"{what}: integer in range required")
    return value


def _labels(value: object, what: str) -> frozenset[str]:
    if not isinstance(value, list) or not value:
        raise _fail(f"{what}: non-empty label list required")
    items = cast(list[object], value)
    if any(not isinstance(v, str) or not _LABEL.match(v) for v in items):
        raise _fail(f"{what}: label list invalid")
    return frozenset(cast(list[str], items))


def load_policy(path: Path, repo: Path) -> SpatialPolicy:
    try:
        record = _obj(json.loads(path.read_text(encoding="utf-8")), "policy")
    except (OSError, ValueError):
        raise _fail("policy: unreadable JSON") from None
    if frozenset(record) != POLICY_FIELDS:
        raise _fail("policy: fields invalid")
    if (
        record["schema"] != POLICY_SCHEMA
        or record["analyzer_version"] != ANALYZER_VERSION
    ):
        raise _fail("policy: schema or analyzer version invalid")
    version = str(record["version"])
    if not _VERSION.match(version):
        raise _fail("version: semantic version required")
    if path.stem != version or path.parent.name != record["policy_id"]:
        raise _fail("policy: file location differs from identity")
    pattern = _obj(record["pattern"], "pattern")
    if frozenset(pattern) != PATTERN_FIELDS:
        raise _fail("pattern: fields invalid")
    group = _obj(record["cluster"], "cluster")
    if frozenset(group) != CLUSTER_FIELDS:
        raise _fail("cluster: fields invalid")
    linear = _labels(pattern["linear_classes"], "pattern.linear_classes")
    ring = _labels(pattern["ring_classes"], "pattern.ring_classes")
    if linear & ring:
        raise _fail("pattern: a class cannot be both linear and ring")
    selection = _obj(record["selection"], "selection")
    try:
        splits = load_splits(repo / "services/vision-service/datasets")
    except SplitGovernanceError as exc:
        raise _fail(f"catalog: {exc}") from None
    split = splits.get(str(selection.get("split")))
    if split is None or not split.sealed or selection.get("partition") != "CALIBRATION":
        raise _fail("selection: parameters must come from a sealed split's CALIBRATION")
    policy = SpatialPolicy(
        policy_id=str(record["policy_id"]),
        version=version,
        min_candidate_confidence=_number(
            pattern["min_candidate_confidence"],
            "pattern.min_candidate_confidence",
            0,
            1,
        ),
        cluster_link_distance=_number(
            pattern["cluster_link_distance"],
            "pattern.cluster_link_distance",
            0,
            math.sqrt(2),
        ),
        min_cluster_members=_integer(
            pattern["min_cluster_members"], "pattern.min_cluster_members", 2, 256
        ),
        max_isolated_in_pure=_integer(
            pattern["max_isolated_in_pure"], "pattern.max_isolated_in_pure", 0, 256
        ),
        linear_classes=linear,
        ring_classes=ring,
        min_similarity=_number(group["min_similarity"], "cluster.min_similarity", 0, 1),
        min_components=_integer(
            group["min_components"], "cluster.min_components", 2, 4096
        ),
        time_window_seconds=_integer(
            group["time_window_seconds"], "cluster.time_window_seconds", 1, 366 * 86400
        ),
    )
    ref = _obj(record["evaluation"], "evaluation")
    sha = str(ref.get("sha256", ""))
    try:
        data = (repo / str(ref.get("path", ""))).read_bytes()
    except OSError:
        raise _fail("evaluation: report missing") from None
    if not _SHA.match(sha) or hashlib.sha256(data).hexdigest() != sha:
        raise _fail("evaluation: report differs from its pinned sha256")
    report = _obj(json.loads(data), "evaluation")
    if report.get("final_test_digest") != split.final_test_digest:
        raise _fail("evaluation: report is not on the split's sealed FINAL_TEST")
    if report.get("spatial_policy") != policy_parameters(policy):
        raise _fail("evaluation: report applied different parameters")
    return policy


def policy_parameters(policy: SpatialPolicy) -> dict[str, Any]:
    """The exact parameter block a policy record and its evaluation report carry."""
    return {
        "pattern": {
            "min_candidate_confidence": policy.min_candidate_confidence,
            "cluster_link_distance": policy.cluster_link_distance,
            "min_cluster_members": policy.min_cluster_members,
            "max_isolated_in_pure": policy.max_isolated_in_pure,
            "linear_classes": sorted(policy.linear_classes),
            "ring_classes": sorted(policy.ring_classes),
        },
        "cluster": {
            "min_similarity": policy.min_similarity,
            "min_components": policy.min_components,
            "time_window_seconds": policy.time_window_seconds,
        },
    }


def load_policies(repo: Path) -> dict[str, SpatialPolicy]:
    out: dict[str, SpatialPolicy] = {}
    for path in sorted((repo / POLICY_DIR).glob("*/*.json")):
        policy = load_policy(path, repo)
        out[policy.key] = policy
    if not out:
        raise _fail("no spatial policy committed")
    return out


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    repo = Path(args[0]) if args else Path(".")
    try:
        policies = load_policies(repo)
    except SpatialPolicyError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}))
        return 1
    print(json.dumps({"status": "OK", "policies": sorted(policies)}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
