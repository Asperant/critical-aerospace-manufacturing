from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest
from ai_intelligence.predictive.history_v3 import (
    HistoryV3Error,
    build_m2_dataset_from_history_v3,
    load_history_v3_export,
    m2_binding_gaps,
    m3_binding_gaps,
)
from ai_intelligence.predictive.m2 import (
    M2IntervalCalibrator,
    M2Partition,
    M2Predictor,
    compare_m2_baselines,
    evaluate_m2,
    fit_historical_route_family_mean,
    fit_nominal_remaining_work,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = (
    ROOT
    / "services/manufacturing-simulator/contracts/v3/operational-history-export.contract-test.json"
)
PUBLISHED_M2_EXPORT = ROOT / "evidence/WP-SIM-007/history-export-20261219-001"


def _canonical(document: object) -> bytes:
    return json.dumps(
        document, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _record(run: dict[str, object], index: int = 0) -> dict[str, object]:
    simulation_time = run["simulation_time"]
    assert isinstance(simulation_time, dict)
    unit = simulation_time["unit"]
    return {
        "provenance_class": "SYNTHETIC",
        "scenario_id": run["scenario_id"],
        "scenario_version": run["scenario_version"],
        "seed_set_id": run["seed_set_id"],
        "seed_set_version": run["seed_set_version"],
        "seed": run["seed"],
        "simulator_version": run["simulator_version"],
        "simulation_time_unit": unit,
        "world_id": run["world_id"],
        "simulation_run_id": run["simulation_run_id"],
        "scenario_revision_sha256": run["scenario_revision_sha256"],
        "event_index": index,
        "simulation_time": {"tick": index, "unit": unit},
        "canonical_references": {
            "binding_status": "UNBOUND",
            "core_snapshot_digest": None,
            "product_family": None,
            "lot": None,
            "route": None,
            "operation": None,
            "resource": None,
            "serialized_component": None,
        },
        "event": {"kind": "PROCESS_COMPLETED", "attributes": {}},
        "branch_id": run["branch_id"],
        "core_snapshot_digest": None,
    }


def _write_export(tmp_path: Path, records: list[dict[str, object]]) -> Path:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    lines = [_canonical(record) + b"\n" for record in records]
    event_bytes = b"".join(lines)
    run["event_count"] = len(records)
    run["event_history_sha256"] = hashlib.sha256(event_bytes).hexdigest()
    run["canonical_binding_status"] = "UNBOUND"
    bundle["event_history_sha256"] = hashlib.sha256(event_bytes).hexdigest()
    bundle["records"] = records
    (tmp_path / "events.jsonl").write_bytes(event_bytes)
    manifest = {key: value for key, value in bundle.items() if key != "records"}
    (tmp_path / "manifest.json").write_bytes(_canonical(manifest) + b"\n")
    return tmp_path


def test_loads_exact_v3_manifest_and_jsonl_without_inventing_bindings(
    tmp_path: Path,
) -> None:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    export = load_history_v3_export(_write_export(tmp_path, [_record(run)]))

    assert len(export.records) == 1
    assert m2_binding_gaps(export) == ("M2_CORE_BOUND_LOT_RECORDS_MISSING",)
    assert "M3_AUTHENTICATED_VISION_JOIN_REQUIRED" in m3_binding_gaps(export)


def test_rejects_duplicate_event_indexes_even_when_digests_are_consistent(
    tmp_path: Path,
) -> None:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    duplicated = _record(run)
    _write_export(tmp_path, [duplicated, copy.deepcopy(duplicated)])

    with pytest.raises(HistoryV3Error, match="RUN_EVENT_ORDER_OR_INDEX_MISMATCH"):
        load_history_v3_export(tmp_path)


def test_rejects_event_stream_tampering_before_contract_use(tmp_path: Path) -> None:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    _write_export(tmp_path, [_record(run)])
    (tmp_path / "events.jsonl").write_bytes(b"{}\n")

    with pytest.raises(HistoryV3Error, match="EVENT_STREAM_DIGEST_MISMATCH"):
        load_history_v3_export(tmp_path)


def test_published_authenticated_export_is_m2_eligible_but_not_m3_eligible() -> None:
    export = load_history_v3_export(PUBLISHED_M2_EXPORT)

    assert len(export.records) == 24
    assert m2_binding_gaps(export) == ()
    assert "M3_SERIALIZED_COMPONENT_HISTORY_MISSING" in m3_binding_gaps(export)
    assert "M3_AUTHENTICATED_VISION_JOIN_REQUIRED" in m3_binding_gaps(export)


def test_m2_dataset_builder_uses_exact_runs_and_leakage_safe_lot_groups() -> None:
    export = load_history_v3_export(PUBLISHED_M2_EXPORT)
    dataset = build_m2_dataset_from_history_v3(
        export,
        nominal_remaining_work_by_route={("SIM-HISTORY-ROUTE-001", "route-r1"): 4},
        nominal_work_profile_sha256=hashlib.sha256(
            (
                ROOT
                / "evidence/WP-ML-003/m2-history-v3-20261219/nominal-work-profile.json"
            ).read_bytes()
        ).hexdigest(),
        feature_set_version="m2-history-v3-features-v1",
        label_definition_version="remaining-cycle-time-v1",
        split_id="m2-history-20261219-001",
    )

    assert len(dataset.examples) == 4
    assert [
        len(dataset.rows(partition))
        for partition in (
            M2Partition.TRAIN,
            M2Partition.VALIDATION,
            M2Partition.TEST,
        )
    ] == [1, 2, 1]
    assert len({example.split_group_id for example in dataset.examples}) == 4
    assert all(example.due_date is None for example in dataset.examples)
    assert sorted(example.remaining_cycle_time for example in dataset.examples) == [
        3.0,
        4.0,
        4.0,
        5.0,
    ]

    baseline_estimators = (
        fit_nominal_remaining_work(dataset),
        fit_historical_route_family_mean(dataset),
    )
    predictors = tuple(
        M2Predictor(
            estimator,
            M2IntervalCalibrator.fit(
                estimator,
                dataset,
                coverage_level=0.8,
                version=f"{estimator.algorithm.value}-calibration-v1",
            ),
        )
        for estimator in baseline_estimators
    )
    comparison = compare_m2_baselines(predictors[0], predictors[1], dataset)
    result = evaluate_m2(predictors[1], dataset)

    assert result.sample_count == 1
    assert result.tardiness_sample_count == 0
    assert result.tardiness_pr_auc is None
    assert comparison.promotion_decision == "NOT_MADE_BY_TRAINING_OR_EVALUATION"
