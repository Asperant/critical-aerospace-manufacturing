"""Tests for M2 tardiness label provenance and multi-visit history_v3 ingestion."""

from __future__ import annotations

import hashlib
import json
from types import MappingProxyType
from typing import Any

import pytest
from ai_intelligence.predictive.history_v3 import (
    HistoryV3Error,
    HistoryV3Export,
    build_m2_dataset_from_history_v3_exports,
    m2_lineage_groups_for_history_v3_exports,
    m2_split_manifest_id_for_exports,
)
from ai_intelligence.predictive.m2 import (
    M2IntervalCalibrator,
    M2Partition,
    M2Predictor,
    evaluate_m2,
    fit_historical_route_family_mean,
    fit_nominal_remaining_work,
    fit_ridge_regression,
)


def _cohort_export(cohort_idx: int) -> HistoryV3Export:
    run_id = f"sim-run-{cohort_idx:02d}"
    route_id = f"SIM-HISTORY-COHORT-{cohort_idx:02d}-ROUTE"
    route_rev = f"route-cohort-{cohort_idx:02d}-r1"
    family_id = f"C{cohort_idx:02d}-FAMILY"
    digest = hashlib.sha256(f"snap-{cohort_idx}".encode()).hexdigest()
    config_sha = hashlib.sha256(f"cfg-{cohort_idx}".encode()).hexdigest()
    records: list[dict[str, Any]] = []
    event_index = 0
    for lot_num in range(1, 4):
        lot_id = f"C{cohort_idx:02d}-LOT-{lot_num}"
        due_at = 6 if lot_num == 1 else 40
        start_tick = (lot_num - 1) * 8
        comp_tick = start_tick + 8
        base_refs = {
            "binding_status": "BOUND",
            "product_family": {"id": family_id, "revision": "family-r1"},
            "route": {"id": route_id, "revision": route_rev},
            "lot": {"id": lot_id, "revision": "lot-r1"},
            "serialized_component": {"id": f"{lot_id}-COMP", "revision": "comp-r1"},
        }
        for kind, tick, attrs, op in (
            (
                "LOT_RELEASED",
                0,
                {"due_at": due_at, "due_at_source": "SIMULATOR_SCENARIO_CONFIG"},
                None,
            ),
            (
                "DISPATCH_STARTED",
                start_tick,
                {"route_step": "OP-10"},
                {"id": "OP-10", "revision": "visit-r1"},
            ),
            (
                "PROCESS_COMPLETED",
                start_tick + 4,
                {"route_step": "OP-10"},
                {"id": "OP-10", "revision": "visit-r1"},
            ),
            (
                "DISPATCH_STARTED",
                start_tick + 4,
                {"route_step": "OP-20"},
                {"id": "OP-20", "revision": "visit-r1"},
            ),
            (
                "PROCESS_COMPLETED",
                comp_tick,
                {"route_step": "OP-20"},
                {"id": "OP-20", "revision": "visit-r1"},
            ),
            ("LOT_COMPLETED", comp_tick, {}, None),
        ):
            refs = dict(base_refs)
            if op is not None:
                refs["operation"] = op
            records.append(
                {
                    "simulation_run_id": run_id,
                    "seed": 100 + cohort_idx,
                    "event_index": event_index,
                    "simulation_time": {"tick": tick},
                    "simulation_time_unit": "us",
                    "scenario_id": "core-bound-m2-tardiness-cohort",
                    "scenario_version": "1.0.0",
                    "scenario_revision_sha256": f"sha256:{config_sha}",
                    "core_snapshot_digest": digest,
                    "canonical_references": refs,
                    "event": {"kind": kind, "attributes": attrs},
                }
            )
            event_index += 1
    manifest = {
        "provenance_class": "SYNTHETIC",
        "oracle_data_included": False,
        "core_binding_status": "BOUND",
        "scenario": {
            "scenario_id": "core-bound-m2-tardiness-cohort",
            "scenario_version": "1.0.0",
            "scenario_family": "m2-tardiness-cohort-v1",
            "simulator_version": "opsem-1",
            "simulation_time_unit": "us",
            "config_sha256": f"sha256:{config_sha}",
        },
        "runs": [
            {
                "simulation_run_id": run_id,
                "core_snapshot_digests": [digest],
            }
        ],
    }
    manifest_sha = hashlib.sha256(
        json.dumps(manifest, sort_keys=True).encode("utf-8")
    ).hexdigest()
    event_sha = hashlib.sha256(
        json.dumps(records, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return HistoryV3Export(
        manifest=MappingProxyType(manifest),
        records=tuple(records),
        manifest_sha256=manifest_sha,
        event_history_sha256=event_sha,
    )


def test_history_v3_extracts_multivisit_tardiness_labels_and_trains_b2() -> None:
    exports = tuple(_cohort_export(i) for i in range(1, 9))
    nom = {
        (f"SIM-HISTORY-COHORT-{i:02d}-ROUTE", f"route-cohort-{i:02d}-r1"): 8.0
        for i in range(1, 9)
    }
    groups = sorted(set(m2_lineage_groups_for_history_v3_exports(exports).values()))
    n = len(groups)
    split_assign: dict[str, M2Partition] = {}
    for i, group in enumerate(groups):
        if i < int(n * 0.5):
            split_assign[group] = M2Partition.TRAIN
        elif i < int(n * 0.625):
            split_assign[group] = M2Partition.VALIDATION
        elif i < int(n * 0.75):
            split_assign[group] = M2Partition.CAL
        else:
            split_assign[group] = M2Partition.TEST

    dataset = build_m2_dataset_from_history_v3_exports(
        exports,
        nominal_remaining_work_by_route=nom,
        nominal_work_profile_sha256=hashlib.sha256(b"test-profile").hexdigest(),
        feature_set_version="m2-history-v3-features-v2",
        label_definition_version="remaining-cycle-time-v1",
        split_id=m2_split_manifest_id_for_exports(exports),
        split_assignments=split_assign,
    )
    for part in (
        M2Partition.TRAIN,
        M2Partition.VALIDATION,
        M2Partition.CAL,
        M2Partition.TEST,
    ):
        for row in dataset.rows(part):
            assert row.due_date is not None
            assert row.due_date_known_at == 0
            assert row.due_date_known_at <= row.feature_cutoff_time

    b0 = fit_nominal_remaining_work(dataset)
    b1 = fit_historical_route_family_mean(dataset)
    b2 = fit_ridge_regression(dataset, dataset.feature_names(), l2_penalty=1.0)
    for est in (b0, b1, b2):
        cal = M2IntervalCalibrator.fit(
            est,
            dataset,
            coverage_level=0.8,
            version=f"{est.algorithm.value.lower()}-cal-v1",
        )
        ev = evaluate_m2(M2Predictor(est, cal), dataset)
        assert ev.tardiness_sample_count > 0
        assert ev.tardy_count > 0
        assert ev.tardiness_pr_auc is not None
        assert ev.tardiness_brier_score is not None
        assert ev.tardiness_calibration_error is not None


def test_history_v3_rejects_invalid_release_due_at() -> None:
    exports = [_cohort_export(i) for i in range(1, 5)]
    bad_records = []
    for rec in exports[0].records:
        rec_copy = dict(rec)
        if rec_copy.get("event", {}).get("kind") == "LOT_RELEASED":
            event_copy = dict(rec_copy["event"])
            attrs = dict(event_copy["attributes"])
            attrs["due_at"] = -5
            event_copy["attributes"] = attrs
            rec_copy["event"] = event_copy
        bad_records.append(rec_copy)
    exports[0] = HistoryV3Export(
        manifest=exports[0].manifest,
        records=tuple(bad_records),
        manifest_sha256=exports[0].manifest_sha256,
        event_history_sha256=exports[0].event_history_sha256,
    )
    nom = {
        (f"SIM-HISTORY-COHORT-{i:02d}-ROUTE", f"route-cohort-{i:02d}-r1"): 8.0
        for i in range(1, 5)
    }
    groups = sorted(
        set(m2_lineage_groups_for_history_v3_exports(tuple(exports)).values())
    )
    split_assign = {g: M2Partition.TRAIN for g in groups}
    with pytest.raises(HistoryV3Error, match="M2_RELEASE_DUE_AT_INVALID"):
        build_m2_dataset_from_history_v3_exports(
            tuple(exports),
            nominal_remaining_work_by_route=nom,
            nominal_work_profile_sha256=hashlib.sha256(b"test-profile").hexdigest(),
            feature_set_version="m2-history-v3-features-v2",
            label_definition_version="remaining-cycle-time-v1",
            split_id=m2_split_manifest_id_for_exports(tuple(exports)),
            split_assignments=split_assign,
        )
