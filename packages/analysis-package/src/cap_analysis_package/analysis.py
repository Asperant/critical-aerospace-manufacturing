"""Content-addressed AnalysisPackage, frozen inputs and report interfaces."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from .metrics import (
    SCHEDULE_METRIC_DEFINITIONS_V1,
    SchedulePlanV1,
    ScheduleStabilityV1,
    compare_schedule_plans_v1,
)


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _digest(prefix: str, value: object) -> str:
    return prefix + hashlib.sha256(_canonical_json(value)).hexdigest()


def _decimal(value: Decimal) -> str:
    rounded = value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)
    if rounded == 0:
        rounded = Decimal(0)
    return format(rounded, "f")


@dataclass(frozen=True, slots=True)
class FrozenInputV1:
    campaign_id: str
    analysis_unit: str
    raw_output_refs: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        if (
            not self.campaign_id.strip()
            or not self.analysis_unit.strip()
            or not self.raw_output_refs
        ):
            raise ValueError(
                "campaign, analysis unit, and raw output refs are required"
            )
        if tuple(sorted(self.raw_output_refs)) != self.raw_output_refs:
            raise ValueError("raw output references must be canonically sorted")
        refs = tuple(ref for ref, _ in self.raw_output_refs)
        if len(set(refs)) != len(refs):
            raise ValueError("raw output refs must be unique")
        for ref, digest in self.raw_output_refs:
            if (
                not ref.strip()
                or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest)
            ):
                raise ValueError("each raw output ref needs a lowercase SHA-256")

    @property
    def input_digest(self) -> str:
        return _digest(
            "fi_",
            {
                "schema": "frozen-input/v1",
                "campaign_id": self.campaign_id,
                "analysis_unit": self.analysis_unit,
                "raw_output_refs": self.raw_output_refs,
            },
        )


@dataclass(frozen=True, slots=True)
class AnalysisPackageV1:
    package_version: str = "1.0.0"
    serializer_version: str = "canonical-json-decimal-6-half-even/v1"
    bootstrap_resamples: int = 10_000
    confidence_level: str = "0.95"
    multiple_comparison_method: str = "HOLM_WITHIN_RESEARCH_QUESTION_FAMILY"
    metric_definition_ids: tuple[str, ...] = tuple(
        definition.definition_id for definition in SCHEDULE_METRIC_DEFINITIONS_V1
    )

    def __post_init__(self) -> None:
        if self.bootstrap_resamples != 10_000 or self.confidence_level != "0.95":
            raise ValueError(
                "AnalysisPackage v1 pins 10,000 paired bootstrap resamples and 95% CI"
            )
        if self.multiple_comparison_method != "HOLM_WITHIN_RESEARCH_QUESTION_FAMILY":
            raise ValueError("AnalysisPackage v1 pins Holm within an RQ family")
        if self.metric_definition_ids != tuple(
            d.definition_id for d in SCHEDULE_METRIC_DEFINITIONS_V1
        ):
            raise ValueError("metric definitions differ from the versioned v1 set")

    @property
    def package_id(self) -> str:
        return _digest(
            "ap_",
            {
                "schema": "analysis-package/v1",
                "package_version": self.package_version,
                "serializer_version": self.serializer_version,
                "bootstrap_resamples": self.bootstrap_resamples,
                "confidence_level": self.confidence_level,
                "multiple_comparison_method": self.multiple_comparison_method,
                "metric_definition_ids": self.metric_definition_ids,
            },
        )


@dataclass(frozen=True, slots=True)
class TableDataV1:
    table_id: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]

    def __post_init__(self) -> None:
        if not self.table_id.strip() or not self.columns:
            raise ValueError("table identity and columns are required")
        if any(len(row) != len(self.columns) for row in self.rows):
            raise ValueError("each table row must match its columns")


@dataclass(frozen=True, slots=True)
class FigureDataV1:
    figure_id: str
    kind: str
    x_label: str
    y_label: str
    series: tuple[tuple[str, tuple[Decimal, ...]], ...]

    def __post_init__(self) -> None:
        if not all(
            item.strip()
            for item in (self.figure_id, self.kind, self.x_label, self.y_label)
        ):
            raise ValueError("figure metadata is required")
        if not self.series:
            raise ValueError("figure requires at least one series")
        if len({name for name, _ in self.series}) != len(self.series):
            raise ValueError("figure series names must be unique")
        if len({len(values) for _, values in self.series}) != 1:
            raise ValueError("figure series must share a common x-axis length")


@dataclass(frozen=True, slots=True)
class AnalysisResultV1:
    package_id: str
    frozen_input_id: str
    output_digest: str
    metrics: ScheduleStabilityV1
    table: TableDataV1
    figure: FigureDataV1
    canonical_bytes: bytes


def analyze_schedule_pair_v1(
    package: AnalysisPackageV1,
    frozen_input: FrozenInputV1,
    baseline: SchedulePlanV1,
    candidate: SchedulePlanV1,
) -> AnalysisResultV1:
    """Analyze plans only when both exact plan digests are in frozen input."""

    def plan_digest(plan: SchedulePlanV1) -> str:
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

    bound = {digest for _, digest in frozen_input.raw_output_refs}
    if plan_digest(baseline) not in bound or plan_digest(candidate) not in bound:
        raise ValueError("both plan digests must be bound by the frozen raw input")
    metrics = compare_schedule_plans_v1(baseline, candidate)
    table = TableDataV1(
        table_id="schedule-stability-v1",
        columns=("metric_id", "value", "unit", "definition_id"),
        rows=(
            (
                SCHEDULE_METRIC_DEFINITIONS_V1[0].metric_id,
                str(metrics.assignment_changes),
                SCHEDULE_METRIC_DEFINITIONS_V1[0].unit,
                metrics.definition_ids[0],
            ),
            (
                SCHEDULE_METRIC_DEFINITIONS_V1[1].metric_id,
                str(metrics.changed_machine_count),
                SCHEDULE_METRIC_DEFINITIONS_V1[1].unit,
                metrics.definition_ids[1],
            ),
            (
                SCHEDULE_METRIC_DEFINITIONS_V1[2].metric_id,
                "NA"
                if metrics.sequence_pair_disruption is None
                else _decimal(metrics.sequence_pair_disruption),
                SCHEDULE_METRIC_DEFINITIONS_V1[2].unit,
                metrics.definition_ids[2],
            ),
            (
                SCHEDULE_METRIC_DEFINITIONS_V1[3].metric_id,
                _decimal(metrics.start_shift_median_seconds),
                SCHEDULE_METRIC_DEFINITIONS_V1[3].unit,
                metrics.definition_ids[3],
            ),
            (
                SCHEDULE_METRIC_DEFINITIONS_V1[4].metric_id,
                _decimal(metrics.changed_assignment_percentage),
                SCHEDULE_METRIC_DEFINITIONS_V1[4].unit,
                metrics.definition_ids[4],
            ),
        ),
    )
    figure = FigureDataV1(
        figure_id="schedule-stability-comparison-v1",
        kind="METRIC_BAR",
        x_label="metric_id",
        y_label="value",
        series=(
            (
                "candidate_vs_baseline",
                tuple(
                    Decimal(row[1]) if row[1] != "NA" else Decimal(0)
                    for row in table.rows
                ),
            ),
        ),
    )
    payload: dict[str, Any] = {
        "schema": "analysis-result/v1",
        "package_id": package.package_id,
        "frozen_input_id": frozen_input.input_digest,
        "baseline_plan_id": baseline.plan_id,
        "candidate_plan_id": candidate.plan_id,
        "metric_definition_ids": metrics.definition_ids,
        "metrics": {
            "comparable_operation_count": metrics.comparable_operation_count,
            "assignment_changes": metrics.assignment_changes,
            "changed_machine_count": metrics.changed_machine_count,
            "sequence_pair_disruption": None
            if metrics.sequence_pair_disruption is None
            else _decimal(metrics.sequence_pair_disruption),
            "start_shift_median_seconds": _decimal(metrics.start_shift_median_seconds),
            "changed_assignment_percentage": _decimal(
                metrics.changed_assignment_percentage
            ),
        },
        "table": {
            "table_id": table.table_id,
            "columns": table.columns,
            "rows": table.rows,
        },
        "figure": {
            "figure_id": figure.figure_id,
            "kind": figure.kind,
            "x_label": figure.x_label,
            "y_label": figure.y_label,
            "series": [
                (name, tuple(_decimal(value) for value in values))
                for name, values in figure.series
            ],
        },
    }
    serialized = _canonical_json(payload)
    return AnalysisResultV1(
        package_id=package.package_id,
        frozen_input_id=frozen_input.input_digest,
        output_digest=hashlib.sha256(serialized).hexdigest(),
        metrics=metrics,
        table=table,
        figure=figure,
        canonical_bytes=serialized,
    )
