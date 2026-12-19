"""Spatial pattern and cross-component cluster evaluation (WP-VIS-006; FR-VIS-010).

Data: ``vision-synthetic-sv-split@1`` (SYNTHETIC; S1 procedural generator). Results
are synthetic held-out evaluation only, never real/public held-out evaluation.

Perception input (end to end, as in serving): ``vision-sv-defect-detector@1.0.0``
detections (score >= ``FLOOR``), each scored by ``vision-sv-ood-knn@1.0.0`` on its
detected box and decided by the committed ``vision-sv-open-set@1.0.0`` threshold
policy. The candidates are assembled into InspectionObservation-shaped records and
analyzed by ``vision_service.spatial`` exactly as at runtime.

Evaluator-side taxonomy binding (generator scenario family -> expected pattern; never
a runtime input):

  SV-01, SV-09 -> NO_DEFECT_CANDIDATES    SV-02, SV-03, SV-08 -> RANDOM
  SV-04 -> LOCAL_CLUSTER   SV-05 -> RING   SV-06 -> LINEAR_SCRATCH
  SV-07 -> MIXED           SV-10 -> UNKNOWN_PATTERN

Selection: every pattern parameter is chosen on CALIBRATION by macro-F1 over the
expected classes (grid, first maximum in grid order); cluster ``min_similarity`` is
chosen on CALIBRATION by pairwise F1 against recurrence pairs. Both are then applied
unchanged to FINAL_TEST.

Recurrence pairs (cluster ground truth): two components of the same clusterable
family whose generator element footprints (union of element boxes) overlap with
IoU >= ``RECUR_IOU``.

Reported on FINAL_TEST: confusion matrix, per-class precision/recall/F1, accuracy
and macro-F1 with 95 % percentile bootstrap intervals over images, the structured-
pattern hallucination rate on no-pattern families (02 VIS-E5), pairwise cluster
precision/recall/F1, cluster purity and no-pattern components placed in clusters.
Ablation: the same rules on generator-truth elements as perfect perception input
(upper bound of the rules; evaluator-only).

Usage (training environment, repository root):
  patterns.py <sv detector onnx> <sv ood onnx> <out report.json>
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
from evaluate import onnx_detector  # type: ignore[import-not-found]
from ood import _bgr, _images, crop_tensor  # type: ignore[import-not-found]
from vision_service.open_set import load_policy as load_threshold_policy
from vision_service.spatial import (
    PATTERN_CLASSES,
    STRUCTURED,
    SpatialPolicy,
    analyze,
    cluster,
    policy_parameters,
)
from vision_service.splits import require_no_final, samples_for
from vision_service.synthetic import TRAINING_CLASSES

SPLIT = "vision-synthetic-sv-split@1"
THRESHOLD_POLICY = Path(
    "services/vision-service/threshold-policies/vision-sv-open-set/1.0.0.json"
)
IMGSZ = 256
FLOOR = 0.05
RECUR_IOU = 0.3
BOOTSTRAP = 1000
BOOTSTRAP_SEED = 20261219
BASE_TIME = datetime(2026, 12, 1, tzinfo=UTC)
EXPECTED = {
    "SV-01": "NO_DEFECT_CANDIDATES",
    "SV-09": "NO_DEFECT_CANDIDATES",
    "SV-02": "RANDOM",
    "SV-03": "RANDOM",
    "SV-08": "RANDOM",
    "SV-04": "LOCAL_CLUSTER",
    "SV-05": "RING",
    "SV-06": "LINEAR_SCRATCH",
    "SV-07": "MIXED",
    "SV-10": "UNKNOWN_PATTERN",
}
NO_PATTERN_FAMILIES = frozenset({"SV-01", "SV-02", "SV-03", "SV-08", "SV-09"})
CLASSES = [c for c in PATTERN_CLASSES if c != "NOT_EVALUATED"]
GRID = {
    "min_candidate_confidence": [0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.6],
    "cluster_link_distance": [0.06, 0.08, 0.1, 0.12, 0.15, 0.2],
    "min_cluster_members": [3, 4, 5],
    "max_isolated_in_pure": [0, 1],
}
SIMILARITY_GRID = [round(0.5 + 0.025 * k, 3) for k in range(20)]
BASE_POLICY = SpatialPolicy(
    policy_id="vision-sv-spatial",
    version="1.0.0",
    min_candidate_confidence=0.0,
    cluster_link_distance=0.1,
    min_cluster_members=4,
    max_isolated_in_pure=0,
    linear_classes=frozenset({"scratch"}),
    ring_classes=frozenset({"ring"}),
    min_similarity=0.8,
    min_components=2,
    time_window_seconds=7 * 86400,
)


def _norm_box(box: Any, size: int) -> dict[str, Any]:
    x0, y0, x1, y1 = (float(v) for v in box)
    x0, y0 = max(0.0, x0), max(0.0, y0)
    x1, y1 = min(float(size), x1), min(float(size), y1)
    return {
        "kind": "BBOX",
        "frame": "IMAGE_NORMALIZED",
        "x": x0 / size,
        "y": y0 / size,
        "width": max(x1 - x0, 1e-6) / size,
        "height": max(y1 - y0, 1e-6) / size,
    }


def _observation(
    name: str, index: int, defects: list[dict[str, Any]]
) -> dict[str, Any]:
    done = BASE_TIME + timedelta(seconds=60 * index)
    stamp = done.strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "event_type": "vision.inspection-observation",
        "observation_id": f"obs-{name}",
        "inspection_run_id": f"run-{name}",
        "subject": {
            "lot_id": "LOT-EVAL",
            "lot_revision": "1",
            "serialized_component_id": f"SC-{name}",
            "serialized_component_revision": "1",
            "route_visit_id": f"RV-{name}",
        },
        "context": {"world_id": "eval", "simulation_run_id": None, "branch_id": None},
        "source_artifact": {"artifact_id": name},
        "outcome": "DEFECT_CANDIDATES" if defects else "NO_DEFECT_CANDIDATES",
        "review_required": any(
            d["open_set_decision"] != "KNOWN_CLASS" for d in defects
        ),
        "data_quality": {"status": "VALID", "flags": []},
        "defects": defects,
        "pipeline_identity": {"models": [], "evaluation": "patterns.py"},
        "inference": {"started_at": stamp, "completed_at": stamp, "latency_ms": 0},
    }


def perceived(
    names: list[str], images: dict[str, Any], detector: Any, ood: Any, thresholds: Any
) -> dict[str, list[dict[str, Any]]]:
    """Per image: every detection >= FLOOR as an observation defect candidate."""
    out: dict[str, list[dict[str, Any]]] = {}
    for name in names:
        bgr = _bgr(images[name])
        size = bgr.shape[1]
        defects = []
        for k, (cls, score, box) in enumerate(
            sorted(detector(bgr).boxes, key=lambda d: -d[1])
        ):
            if score < FLOOR:
                continue
            anomaly = float(ood.run(None, {"crop": crop_tensor(bgr, box)})[0][0])
            decision = thresholds.decide(float(score), anomaly)
            defects.append(
                {
                    "defect_id": f"d{k}",
                    "open_set_decision": decision,
                    "class_label": None
                    if decision == "UNKNOWN_REVIEW_REQUIRED"
                    else TRAINING_CLASSES[cls],
                    "class_confidence": float(score),
                    "anomaly_score": anomaly,
                    "localization": _norm_box(box, size),
                }
            )
        out[name] = defects
    return out


def oracle_input(
    names: list[str], images: dict[str, Any]
) -> dict[str, list[dict[str, Any]]]:
    """Ablation only: generator-truth elements as perfect perception."""
    out: dict[str, list[dict[str, Any]]] = {}
    for name in names:
        size = images[name].mask.shape[1]
        out[name] = [
            {
                "defect_id": f"t{k}",
                "open_set_decision": "KNOWN_CLASS"
                if e.cls in TRAINING_CLASSES
                else "UNKNOWN_REVIEW_REQUIRED",
                "class_label": e.cls if e.cls in TRAINING_CLASSES else None,
                "class_confidence": 1.0 if e.cls in TRAINING_CLASSES else None,
                "anomaly_score": None,
                "localization": _norm_box(e.box, size),
            }
            for k, e in enumerate(images[name].elements)
        ]
    return out


def _patterns(
    names: list[str], candidates: dict[str, list[dict[str, Any]]], policy: SpatialPolicy
) -> list[dict[str, Any]]:
    return [
        analyze(_observation(n, i, candidates[n]), policy, analyzed_at=BASE_TIME)
        for i, n in enumerate(names)
    ]


def _macro_f1(truth: list[str], pred: list[str]) -> float:
    present = sorted(set(truth))
    f1s = []
    for c in present:
        tp = sum(t == c and p == c for t, p in zip(truth, pred, strict=True))
        fp = sum(t != c and p == c for t, p in zip(truth, pred, strict=True))
        fn = sum(t == c and p != c for t, p in zip(truth, pred, strict=True))
        f1s.append(2 * tp / (2 * tp + fp + fn) if tp else 0.0)
    return float(np.mean(f1s))


def select_pattern(
    names: list[str],
    images: dict[str, Any],
    candidates: dict[str, list[dict[str, Any]]],
) -> tuple[SpatialPolicy, float]:
    truth = [EXPECTED[images[n].family] for n in names]
    best, best_score = BASE_POLICY, -1.0
    keys = list(GRID)
    for values in itertools.product(*(GRID[k] for k in keys)):
        policy = replace(BASE_POLICY, **dict(zip(keys, values, strict=True)))
        pred = [p["pattern_class"] for p in _patterns(names, candidates, policy)]
        score = _macro_f1(truth, pred)
        if score > best_score:
            best, best_score = policy, score
    return best, best_score


def _footprint(image: Any) -> np.ndarray[Any, Any]:
    mask = np.zeros(image.mask.shape, bool)
    for e in image.elements:
        x0, y0, x1, y1 = e.box
        mask[y0:y1, x0:x1] = True
    return mask


def recurrence_pairs(names: list[str], images: dict[str, Any]) -> set[frozenset[str]]:
    clusterable = {
        f for f, c in EXPECTED.items() if c in STRUCTURED | {"UNKNOWN_PATTERN"}
    }
    feet = {n: _footprint(images[n]) for n in names if images[n].family in clusterable}
    pairs: set[frozenset[str]] = set()
    for a, b in itertools.combinations(sorted(feet), 2):
        if images[a].family != images[b].family:
            continue
        inter = np.logical_and(feet[a], feet[b]).sum()
        union = np.logical_or(feet[a], feet[b]).sum()
        if union and inter / union >= RECUR_IOU:
            pairs.add(frozenset((a, b)))
    return pairs


def _cluster_pairs(clusters: list[dict[str, Any]]) -> set[frozenset[str]]:
    pairs: set[frozenset[str]] = set()
    for c in clusters:
        members = [
            m["serialized_component_id"][3:] for m in c["member_serialized_components"]
        ]
        pairs |= {frozenset(p) for p in itertools.combinations(members, 2)}
    return pairs


def _prf(pred: set[frozenset[str]], truth: set[frozenset[str]]) -> dict[str, Any]:
    tp = len(pred & truth)
    p = tp / len(pred) if pred else None
    r = tp / len(truth) if truth else None
    f1 = 2 * tp / (len(pred) + len(truth)) if (pred or truth) else None
    return {
        "true_pairs": len(truth),
        "predicted_pairs": len(pred),
        "tp": tp,
        "precision": p,
        "recall": r,
        "f1": f1,
    }


def select_similarity(
    names: list[str],
    images: dict[str, Any],
    patterns: list[dict[str, Any]],
    policy: SpatialPolicy,
) -> tuple[SpatialPolicy, float | None]:
    truth = recurrence_pairs(names, images)
    best, best_f1 = policy, -1.0
    for s in SIMILARITY_GRID:
        candidate = replace(policy, min_similarity=s)
        f1 = _prf(
            _cluster_pairs(cluster(patterns, candidate, updated_at=BASE_TIME)), truth
        )["f1"]
        if f1 is not None and f1 > best_f1:
            best, best_f1 = candidate, f1
    return best, (best_f1 if best_f1 >= 0 else None)


def pattern_report(
    names: list[str], images: dict[str, Any], patterns: list[dict[str, Any]]
) -> dict[str, Any]:
    truth = [EXPECTED[images[n].family] for n in names]
    pred = [p["pattern_class"] for p in patterns]
    confusion = {
        t: dict(Counter(p for tt, p in zip(truth, pred, strict=True) if tt == t))
        for t in CLASSES
    }
    per_class = {}
    for c in CLASSES:
        tp = sum(t == c and p == c for t, p in zip(truth, pred, strict=True))
        fp = sum(t != c and p == c for t, p in zip(truth, pred, strict=True))
        fn = sum(t == c and p != c for t, p in zip(truth, pred, strict=True))
        per_class[c] = {
            "support": tp + fn,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None,
        }
    no_pattern = [
        i for i, n in enumerate(names) if images[n].family in NO_PATTERN_FAMILIES
    ]
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    acc, macro, halluc = [], [], []
    n = len(names)
    for _ in range(BOOTSTRAP):
        idx = rng.integers(0, n, n)
        t = [truth[i] for i in idx]
        p = [pred[i] for i in idx]
        acc.append(float(np.mean([a == b for a, b in zip(t, p, strict=True)])))
        macro.append(_macro_f1(t, p))
        np_idx = [i for i in idx if i in set(no_pattern)]
        if np_idx:
            halluc.append(float(np.mean([pred[i] in STRUCTURED for i in np_idx])))

    def ci(v: list[float]) -> list[float]:
        return [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))]

    return {
        "n_images": n,
        "families": dict(sorted(Counter(images[x].family for x in names).items())),
        "accuracy": float(np.mean([a == b for a, b in zip(truth, pred, strict=True)])),
        "accuracy_ci95": ci(acc),
        "macro_f1": _macro_f1(truth, pred),
        "macro_f1_ci95": ci(macro),
        "per_class": per_class,
        "confusion": confusion,
        "no_pattern_images": len(no_pattern),
        "structured_hallucination_rate": float(
            np.mean([pred[i] in STRUCTURED for i in no_pattern])
        )
        if no_pattern
        else None,
        "structured_hallucination_rate_ci95": ci(halluc) if halluc else None,
    }


def cluster_report(
    names: list[str],
    images: dict[str, Any],
    patterns: list[dict[str, Any]],
    policy: SpatialPolicy,
) -> dict[str, Any]:
    clusters = cluster(patterns, policy, updated_at=BASE_TIME)
    truth = recurrence_pairs(names, images)
    purity_hits, members_total, no_pattern_members = 0, 0, 0
    for c in clusters:
        fams = [
            images[m["serialized_component_id"][3:]].family
            for m in c["member_serialized_components"]
        ]
        purity_hits += Counter(fams).most_common(1)[0][1]
        members_total += len(fams)
        no_pattern_members += sum(f in NO_PATTERN_FAMILIES for f in fams)
    return {
        "clusters": len(clusters),
        "cluster_sizes": sorted(
            (c["spatial_statistics"]["component_count"] for c in clusters), reverse=True
        ),
        "pairwise": _prf(_cluster_pairs(clusters), truth),
        "family_purity": purity_hits / members_total if members_total else None,
        "no_pattern_components_in_clusters": no_pattern_members,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("detector", type=Path)
    ap.add_argument("ood", type=Path)
    ap.add_argument("out", type=Path)
    args = ap.parse_args()
    repo = Path(".")
    thresholds = load_threshold_policy(THRESHOLD_POLICY, repo)
    images, split = _images()
    cal = samples_for(split, "CALIBRATION", "CALIBRATION")
    require_no_final(split, cal)
    fin = samples_for(split, "FINAL_EVALUATION", "FINAL_TEST")
    detector = onnx_detector(args.detector, IMGSZ)
    ood = ort.InferenceSession(str(args.ood), providers=["CPUExecutionProvider"])
    cal_cand = perceived(cal, images, detector, ood, thresholds)
    fin_cand = perceived(fin, images, detector, ood, thresholds)

    policy, cal_macro = select_pattern(cal, images, cal_cand)
    policy, cal_pair_f1 = select_similarity(
        cal, images, _patterns(cal, cal_cand, policy), policy
    )
    fin_patterns = _patterns(fin, fin_cand, policy)

    oracle_policy, oracle_cal_macro = select_pattern(
        cal, images, oracle_input(cal, images)
    )
    oracle_patterns = _patterns(fin, oracle_input(fin, images), oracle_policy)

    report = {
        "schema": "vision.spatial-evaluation/v1",
        "task": "sv-spatial-pattern",
        "data_lane": "SYNTHETIC (S1 procedural); not real/public held-out evaluation",
        "split": SPLIT,
        "dataset_version": split.dataset_version,
        "final_test_digest": split.final_test_digest,
        "perception": {
            "detector_onnx_sha256": hashlib.sha256(
                args.detector.read_bytes()
            ).hexdigest(),
            "ood_onnx_sha256": hashlib.sha256(args.ood.read_bytes()).hexdigest(),
            "threshold_policy": thresholds.key,
            "detection_floor": FLOOR,
            "confidence": "raw detector score (the open-set thresholds were chosen on raw scores)",
        },
        "taxonomy_binding": {"evaluator_only": True, "expected_by_family": EXPECTED},
        "selection": {
            "partition": "CALIBRATION",
            "pattern_grid": GRID,
            "pattern_objective": "macro-F1 over expected classes, first maximum in grid order",
            "calibration_macro_f1": cal_macro,
            "similarity_grid": SIMILARITY_GRID,
            "similarity_objective": "pairwise F1 against recurrence pairs",
            "calibration_pairwise_f1": cal_pair_f1,
            "calibration_recurrence_pairs": len(recurrence_pairs(cal, images)),
        },
        "spatial_policy": policy_parameters(policy),
        "recurrence_ground_truth": f"same clusterable family and generator element-footprint IoU >= {RECUR_IOU}",
        "final_test": {
            "patterns": pattern_report(fin, images, fin_patterns),
            "clusters": cluster_report(fin, images, fin_patterns, policy),
        },
        "ablation_generator_truth_input": {
            "note": "Rules applied to generator-truth elements as perfect perception; evaluator-only upper bound of the rules, not a runtime path.",
            "calibration_macro_f1": oracle_cal_macro,
            "spatial_policy": policy_parameters(oracle_policy),
            "patterns": pattern_report(fin, images, oracle_patterns),
            "clusters": cluster_report(
                fin,
                images,
                oracle_patterns,
                replace(oracle_policy, min_similarity=policy.min_similarity),
            ),
        },
        "rows": [
            {
                "image": n,
                "family": images[n].family,
                "expected": EXPECTED[images[n].family],
                "predicted": p["pattern_class"],
                "candidates": len(fin_cand[n]),
                "analyzed": p["spatial_statistics"]["analyzed_count"],
            }
            for n, p in zip(fin, fin_patterns, strict=True)
        ],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1) + "\n")
    summary = {k: v for k, v in report.items() if k != "rows"}
    print(json.dumps(summary, indent=1)[:6000])


if __name__ == "__main__":
    main()
