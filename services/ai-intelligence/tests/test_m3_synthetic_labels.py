"""WP-ML-004 Decision D offline synthetic M3 labeling and taxonomy tests."""

from __future__ import annotations

import pytest
from ai_intelligence.predictive.m3 import (
    M3Calibrator,
    M3Context,
    M3DataError,
    M3Feature,
    M3FeatureOrigin,
    M3FinalPartitionDenied,
    M3LabelSource,
    M3Partition,
    M3Predictor,
    M3PrevalenceProfile,
    evaluate_m3,
    fit_route_prior,
)
from ai_intelligence.predictive.m3_synthetic_labels import (
    FROZEN_M3_DEFECT_TAXONOMY_V1,
    M3DefectTaxonomy,
    M3DefectTaxonomyEntry,
    M3OracleOutcomeRecord,
    M3SyntheticLabelError,
    M3SyntheticSampleSpec,
    assert_no_oracle_in_online_input,
    build_synthetic_m3_dataset,
)

PROFILES = {
    M3Partition.TRAIN: M3PrevalenceProfile.FIXTURE_ONLY,
    M3Partition.VALIDATION: M3PrevalenceProfile.FIXTURE_ONLY,
    M3Partition.CAL: M3PrevalenceProfile.FIXTURE_ONLY,
    M3Partition.TEST: M3PrevalenceProfile.FIXTURE_ONLY,
    M3Partition.FINAL: M3PrevalenceProfile.UNKNOWN,
}


def _pair(
    index: int,
    partition: M3Partition,
    *,
    defect_present: bool | None,
    defect_family: str | None,
    source: M3LabelSource = M3LabelSource.SIMULATOR_ORACLE,
    source_reference: str | None = None,
    feature_origin: M3FeatureOrigin = M3FeatureOrigin.OBSERVED_OPERATIONAL,
    feature_source_ref: str | None = None,
    derived_from_model_prediction: bool = False,
    oracle_branch_override: str | None = None,
    vision_observation_id: str | None = "obs-vision-read-001",
) -> tuple[M3SyntheticSampleSpec, M3OracleOutcomeRecord]:
    prediction_time = (
        20 + index
        if partition is M3Partition.TRAIN
        else 50 + index
        if partition in {M3Partition.VALIDATION, M3Partition.CAL}
        else 100 + index
    )
    feature_time = prediction_time - 2
    world_id = "DEMO-WORLD"
    run_id = f"sim-run-{index:02d}"
    branch_id = "PRIMARY"
    comp_id = f"SYN-COMP-{index:02d}"
    comp_rev = f"component-r{index + 1}"
    visit_id = f"visit-{index % 3}"
    op_id = f"OP-{index % 2}"
    op_rev = "op-r1"

    sample = M3SyntheticSampleSpec(
        sample_id=f"m3-syn-{index:02d}",
        world_id=world_id,
        simulation_run_id=run_id,
        branch_id=branch_id,
        serialized_component_id=comp_id,
        serialized_component_revision=comp_rev,
        route_visit_id=visit_id,
        operation_id=op_id,
        operation_revision=op_rev,
        input_revision=f"input-r{index + 1}",
        prediction_time=prediction_time,
        feature_cutoff_time=feature_time,
        simulation_time_unit="simulation-second",
        context=M3Context(
            route_family="route-alpha" if index % 2 == 0 else "route-beta",
            process_family="finish-cnc",
            machine_id="CNC-01",
            recipe_version="recipe-r1",
            load_regime="nominal",
            observed_at=feature_time,
        ),
        features={
            "spindle_drift": M3Feature(
                value=1.5 if defect_present else 0.2,
                observed_at=feature_time,
                origin=feature_origin,
                source_reference=feature_source_ref or f"telemetry:{comp_id}",
            )
        },
        partition=partition,
        vision_observation_id=vision_observation_id,
    )
    resolved_ref = (
        None
        if defect_present is None
        else (source_reference or f"oracle-truth:{run_id}:{comp_id}:{visit_id}")
    )
    outcome = M3OracleOutcomeRecord(
        world_id=world_id,
        simulation_run_id=run_id,
        branch_id=oracle_branch_override or branch_id,
        serialized_component_id=comp_id,
        serialized_component_revision=comp_rev,
        route_visit_id=visit_id,
        operation_id=op_id,
        operation_revision=op_rev,
        source=source,
        defect_present=defect_present,
        defect_family=defect_family,
        observed_at=None if defect_present is None else prediction_time + 10,
        source_reference=resolved_ref,
        derived_from_model_prediction=derived_from_model_prediction,
    )
    return sample, outcome


def test_frozen_defect_taxonomy_digest_and_tamper_rejection() -> None:
    entries = list(FROZEN_M3_DEFECT_TAXONOMY_V1.entries.values())
    rebuilt = M3DefectTaxonomy.build("m3-defect-taxonomy-v1", entries)
    assert rebuilt.taxonomy_sha256 == FROZEN_M3_DEFECT_TAXONOMY_V1.taxonomy_sha256
    with pytest.raises(M3SyntheticLabelError, match="SHA-256 digest"):
        M3DefectTaxonomy(
            taxonomy_version="m3-defect-taxonomy-v1",
            entries={entries[0].defect_family: entries[0]},
            taxonomy_sha256="0" * 64,
            frozen=True,
        )
    with pytest.raises(M3SyntheticLabelError, match="duplicate defect_family"):
        M3DefectTaxonomy.build("m3-defect-taxonomy-v1", [entries[0], entries[0]])


def test_offline_synthetic_m3_dataset_preserves_provenance_and_trains_dev_cal() -> None:
    pairs = [
        _pair(
            0, M3Partition.TRAIN, defect_present=True, defect_family="surface-defect"
        ),
        _pair(1, M3Partition.TRAIN, defect_present=False, defect_family=None),
        _pair(
            2, M3Partition.TRAIN, defect_present=True, defect_family="dimensional-drift"
        ),
        _pair(3, M3Partition.TRAIN, defect_present=False, defect_family=None),
        _pair(
            4,
            M3Partition.VALIDATION,
            defect_present=True,
            defect_family="tool-wear-damage",
        ),
        _pair(5, M3Partition.VALIDATION, defect_present=False, defect_family=None),
        _pair(
            6, M3Partition.CAL, defect_present=True, defect_family="thermal-distortion"
        ),
        _pair(7, M3Partition.CAL, defect_present=False, defect_family=None),
        _pair(
            8, M3Partition.TEST, defect_present=True, defect_family="foreign-material"
        ),
        _pair(9, M3Partition.TEST, defect_present=False, defect_family=None),
        _pair(
            10,
            M3Partition.TEST,
            defect_present=None,
            defect_family=None,
            source=M3LabelSource.CENSORED,
        ),
    ]
    bundle = build_synthetic_m3_dataset(
        dataset_version="m3-syn-dev-v1",
        feature_set_version="m3-syn-features-v1",
        split_id="m3-syn-split-v1",
        split_version="2",
        samples=pairs,
        prevalence_profiles=PROFILES,
    )
    assert bundle.is_synthetic is True
    assert bundle.final_evaluation_authorized is False
    assert bundle.model_promotion_authorized is False
    assert bundle.real_world_accuracy_claim_authorized is False
    assert len(bundle.provenance) == 11
    for example in bundle.dataset.examples:
        assert_no_oracle_in_online_input(example.input)

    manifest = bundle.to_manifest_dict()
    assert manifest["partition_counts"] == {
        "TRAIN": 4,
        "VALIDATION": 2,
        "CAL": 2,
        "TEST": 3,
    }
    assert manifest["provenance"][0]["operation_id"] == "OP-0"
    assert manifest["provenance"][0]["vision_kept_separate_from_label"] is True

    estimator = fit_route_prior(bundle.dataset)
    calibrator = M3Calibrator.fit(estimator, bundle.dataset, version="syn-cal-v1")
    assert calibrator.fit_partition == "CAL"
    predictor = M3Predictor(estimator, calibrator)
    metrics = evaluate_m3(predictor, bundle.dataset, inspection_budget_fraction=0.5)
    assert metrics.sample_count == 2
    assert metrics.positive_count == 1
    assert metrics.censored_count == 1


def test_synthetic_label_guards_reject_oracle_leaks_prediction_labels_vision_mix_and_final() -> (
    None
):
    with pytest.raises(M3DataError, match="Oracle"):
        _pair(
            0,
            M3Partition.TRAIN,
            defect_present=True,
            defect_family="surface-defect",
            feature_origin=M3FeatureOrigin.ORACLE_ONLY,
        )

    with pytest.raises(M3SyntheticLabelError, match="forbidden Oracle"):
        _pair(
            0,
            M3Partition.TRAIN,
            defect_present=True,
            defect_family="surface-defect",
            feature_source_ref="oracle-signal:leak",
        )

    with pytest.raises(M3SyntheticLabelError, match="model predictions"):
        _pair(
            0,
            M3Partition.TRAIN,
            defect_present=True,
            defect_family="surface-defect",
            derived_from_model_prediction=True,
        )

    with pytest.raises(M3SyntheticLabelError, match="model predictions or Vision"):
        _pair(
            0,
            M3Partition.TRAIN,
            defect_present=True,
            defect_family="surface-defect",
            source_reference="prediction:m3-score-001",
        )

    with pytest.raises(M3FinalPartitionDenied):
        _pair(0, M3Partition.FINAL, defect_present=False, defect_family=None)

    conflated = _pair(
        0,
        M3Partition.TRAIN,
        defect_present=True,
        defect_family="surface-defect",
        source_reference="obs-vision-read-001",
        vision_observation_id="obs-vision-read-001",
    )
    mismatched_branch = _pair(
        1,
        M3Partition.VALIDATION,
        defect_present=False,
        defect_family=None,
        oracle_branch_override="BRANCH-OTHER",
    )
    unknown_family = _pair(
        2,
        M3Partition.CAL,
        defect_present=True,
        defect_family="unapproved-family",
    )

    for bad_pair in (conflated, mismatched_branch, unknown_family):
        with pytest.raises(M3SyntheticLabelError):
            build_synthetic_m3_dataset(
                dataset_version="m3-bad",
                feature_set_version="f-v1",
                split_id="s-v1",
                samples=[bad_pair],
                prevalence_profiles=PROFILES,
            )


def test_split_manifest_entry_template() -> None:
    entry: M3DefectTaxonomyEntry = FROZEN_M3_DEFECT_TAXONOMY_V1.require_family(
        "surface-defect"
    )
    assert entry.severity_tier == "MAJOR"
