from decimal import Decimal

import pytest
from cap_analysis_package import (
    AnalysisPackageV1,
    FrozenInputV1,
    PairedBootstrapV1,
    ScheduleOperationV1,
    SchedulePlanV1,
    compare_schedule_plans_v1,
    holm_adjust_v1,
    paired_bootstrap_v1,
)
from cap_analysis_package.analysis import analyze_schedule_pair_v1


def plan_digest(plan: SchedulePlanV1) -> str:
    from cap_analysis_package.analysis import _digest

    return _digest(
        "",
        {
            "plan_id": plan.plan_id,
            "operations": [
                {
                    "operation_id": op.operation_id,
                    "machine_id": op.machine_id,
                    "sequence": op.sequence,
                    "start_seconds": op.start_seconds,
                }
                for op in plan.operations
            ],
        },
    )


def plans() -> tuple[SchedulePlanV1, SchedulePlanV1]:
    baseline = SchedulePlanV1(
        "baseline-1",
        (
            ScheduleOperationV1("op-a", "machine-1", 1, 0),
            ScheduleOperationV1("op-b", "machine-1", 2, 10),
            ScheduleOperationV1("op-c", "machine-2", 1, 20),
        ),
    )
    candidate = SchedulePlanV1(
        "candidate-1",
        (
            ScheduleOperationV1("op-a", "machine-1", 2, 5),
            ScheduleOperationV1("op-b", "machine-1", 1, 10),
            ScheduleOperationV1("op-c", "machine-3", 1, 30),
        ),
    )
    return baseline, candidate


def test_scheduler_metrics_are_separate_from_objective_and_versioned() -> None:
    baseline, candidate = plans()
    result = compare_schedule_plans_v1(baseline, candidate)
    assert result.assignment_changes == 1
    assert result.changed_machine_count == 2
    assert result.sequence_pair_disruption == Decimal(1)
    assert result.start_shift_median_seconds == Decimal(5)
    assert result.changed_assignment_percentage == Decimal(
        "33.33333333333333333333333333"
    )
    assert len(set(result.definition_ids)) == 5


def test_frozen_binding_blocks_unlisted_plan_and_regenerates_identically() -> None:
    baseline, candidate = plans()
    frozen = FrozenInputV1(
        "campaign-1",
        "ScenarioFamily × Seed",
        tuple(
            sorted(
                (
                    ("raw/baseline.json", plan_digest(baseline)),
                    ("raw/candidate.json", plan_digest(candidate)),
                )
            )
        ),
    )
    package = AnalysisPackageV1()
    first = analyze_schedule_pair_v1(package, frozen, baseline, candidate)
    second = analyze_schedule_pair_v1(package, frozen, baseline, candidate)
    assert first.output_digest == second.output_digest
    assert first.canonical_bytes == second.canonical_bytes
    assert first.table.rows[0][0] == "schedule.assignment_changes"
    assert first.figure.kind == "METRIC_BAR"

    unbound = FrozenInputV1(
        "campaign-1", "ScenarioFamily × Seed", (("raw/other.json", "a" * 64),)
    )
    with pytest.raises(ValueError, match="both plan digests"):
        analyze_schedule_pair_v1(package, unbound, baseline, candidate)


def test_paired_bootstrap_preserves_pairs_and_is_deterministic() -> None:
    data = PairedBootstrapV1(
        unit_ids=("family-a/seed-1", "family-a/seed-2", "family-b/seed-1"),
        baseline=(Decimal(10), Decimal(20), Decimal(30)),
        candidate=(Decimal(8), Decimal(18), Decimal(25)),
    )
    first = paired_bootstrap_v1(data, seed_material="campaign-1/metric-1")
    second = paired_bootstrap_v1(data, seed_material="campaign-1/metric-1")
    assert first == second
    assert first.mean_delta_candidate_minus_baseline == Decimal(-3)
    assert first.resamples == 10_000
    assert first.ci_low <= first.mean_delta_candidate_minus_baseline <= first.ci_high


def test_holm_adjustment_is_monotone_and_stays_in_unit_interval() -> None:
    adjusted = holm_adjust_v1(
        {"b": Decimal("0.04"), "a": Decimal("0.01"), "c": Decimal("0.5")}
    )
    assert adjusted == {"a": Decimal("0.03"), "b": Decimal("0.08"), "c": Decimal("0.5")}


def test_analysis_input_rejects_duplicate_refs_and_unbound_digests() -> None:
    with pytest.raises(ValueError, match="unique"):
        FrozenInputV1("c", "u", (("same", "a" * 64), ("same", "b" * 64)))
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        FrozenInputV1("c", "u", (("raw", "bad"),))
