"""SimulationValidationSpec, SimulationValidationRun and RealismReport (WP-SIM-009).

No calibration or validation reference is approved for this simulator, so the only
profile that can run is ABSTRACT_TEST and RL-3 cannot be claimed.

Structural and microcase checks have zero tolerance. The canonical RL-3 thresholds,
bootstrap procedure and warm-up details are not frozen, so the seed set, the 95%
percentile bootstrap and the "interval above zero" rule used here are exploratory
ABSTRACT_TEST choices. No outcome of this module is a formal or final acceptance, and
no canonical SimulationValidationRun result is assigned.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from manufacturing_simulator.baseline import edd, fifo
from manufacturing_simulator.errors import InvalidConfigurationError, SimulatorError
from manufacturing_simulator.exposure import ListPublisher
from manufacturing_simulator.realism.cases import (
    MICRO_CASES,
    REALISM_CASES,
    MicroCase,
    RealismCase,
)
from manufacturing_simulator.realism.runner import (
    Provider,
    RunOutcome,
    all_completed,
    build,
    documents,
    drive,
    evaluate,
    execute,
    record_keys,
)
from manufacturing_simulator.rng import validate_seed
from manufacturing_simulator.snapshot_fork import (
    capture_world_snapshot,
    fork_isolated_world,
    verify_world_snapshot,
)

PROFILE = "ABSTRACT_TEST"
MIN_REPLICATIONS, MAX_REPLICATIONS = 30, 60
BOOTSTRAP_RESAMPLES = 10_000
BOOTSTRAP_SEED = 20261223
FORK_AT = 300


@dataclass(frozen=True)
class SimulationValidationSpec:
    validation_spec_id: str = "WP-SIM-009-REALISM"
    version: str = "1.0.0"
    intended_use: str = (
        "Mechanics and directional-behaviour regression of the operational model."
    )
    realism_profile: str = PROFILE
    seed_set: tuple[int, ...] = tuple(range(1, MIN_REPLICATIONS + 1))
    parameter_profile: str = (
        "Declared in realism/cases.py; ABSTRACT_NORMALIZED and EXPERIMENTAL_CONTROL."
    )
    initialization_mode: str = "COLD_START_TRANSIENT"
    reference_sources: tuple[str, ...] = ()
    required_kpis: tuple[str, ...] = (
        "throughput",
        "wip",
        "cycle_time",
        "queue_time",
        "utilization",
        "availability",
        "downtime",
        "rework",
        "tardiness",
    )
    tolerance_policy: str = (
        "Zero for structural and microcase checks. EXPLORATORY, not canonical: paired "
        "95% percentile bootstrap interval above zero for directional relationships. "
        "No magnitude threshold."
    )
    replication_policy: str = (
        "Deterministic cases: one run plus a reproducibility check. Stochastic "
        "cases: 30 to 60 seeds."
    )
    warm_up_policy: str = "None declared canonically; no sample is excluded."
    horizon_policy: str = "Terminating: until every released lot completes."

    def __post_init__(self) -> None:
        if self.realism_profile != PROFILE:
            raise InvalidConfigurationError(
                f"profile {self.realism_profile!r} is unsupported: no approved "
                "reference or calibration set exists"
            )
        if self.reference_sources:
            raise InvalidConfigurationError("no reference source is approved")
        if not MIN_REPLICATIONS <= len(self.seed_set) <= MAX_REPLICATIONS:
            raise InvalidConfigurationError("a stochastic case needs 30 to 60 seeds")
        if len(set(self.seed_set)) != len(self.seed_set):
            raise InvalidConfigurationError("seeds must be unique")
        for seed in self.seed_set:
            validate_seed(seed)


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    title: str
    disposition: str
    dimensions: tuple[str, ...]
    failures: tuple[str, ...]
    limitations: tuple[str, ...]
    relations: tuple[dict[str, Any], ...]
    arms: Mapping[str, tuple[RunOutcome, ...]]

    def to_document(self) -> dict[str, Any]:
        arms: dict[str, Any] = {}
        for name, runs in self.arms.items():
            summaries = [r.kpi.summary() for r in runs if r.kpi is not None]
            keys = sorted({key for item in summaries for key in item})
            arms[name] = {
                "runs": len(runs),
                "config_digest": runs[0].config_digest,
                "mean_kpis": {
                    key: round(
                        float(np.mean([s[key] for s in summaries if key in s])), 6
                    )
                    for key in keys
                },
                "seed_events_sha256": {
                    str(r.seed): r.events_sha256.removeprefix("sha256:") for r in runs
                },
            }
        return {
            "case_id": self.case_id,
            "title": self.title,
            "disposition": self.disposition,
            "dimensions": list(self.dimensions),
            "failures": list(self.failures),
            "limitations": list(self.limitations),
            "relations": list(self.relations),
            "arms": arms,
        }


def interval(differences: Sequence[float]) -> tuple[float, float, float]:
    """Mean and 95% percentile bootstrap interval of paired differences."""
    values = np.asarray(differences, dtype=float)
    generator = np.random.default_rng(BOOTSTRAP_SEED)
    picks = generator.integers(0, len(values), (BOOTSTRAP_RESAMPLES, len(values)))
    low, high = np.percentile(values[picks].mean(axis=1), [2.5, 97.5])
    return float(values.mean()), float(low), float(high)


def _disposition(failures: Sequence[str], limitations: Sequence[str]) -> str:
    if failures:
        return "FAIL"
    return "CHECKS_MET_WITH_LIMITATIONS" if limitations else "CHECKS_MET"


def _run_failures(arm: str, outcome: RunOutcome) -> list[str]:
    return [f"{arm}/seed={outcome.seed}: {v}" for v in outcome.violations]


def run_micro(case: MicroCase, seed: int = 1) -> CaseResult:
    first, second = execute(case.config, seed), execute(case.config, seed)
    failures = _run_failures("micro", first)
    if first.events_sha256 != second.events_sha256:
        failures.append("NOT_REPRODUCIBLE")
    kpi = first.kpi
    if kpi is not None:
        actual: dict[str, Any] = {
            "completions": {x.lot_id: x.completed_at for x in kpi.lots},
            "queue_times": {x.lot_id: x.queue_time for x in kpi.lots},
            "visits": {x.lot_id: x.completed_visits for x in kpi.lots},
            "busy": {m.machine_id: m.busy_time for m in kpi.machines},
            "downtime": {m.machine_id: m.downtime for m in kpi.machines},
        }
        for name, value in actual.items():
            expected = dict(getattr(case, name))
            if value != expected:
                failures.append(f"{name}: expected {expected}, got {value}")
        if abs(kpi.mean_wip - case.mean_wip) > 1e-12:
            failures.append(f"mean_wip: expected {case.mean_wip}, got {kpi.mean_wip}")
    return CaseResult(
        case.case_id,
        case.title,
        _disposition(failures, ()),
        ("analytic",),
        tuple(failures),
        (),
        (),
        {"micro": (first,)},
    )


def _fork_run(case: RealismCase, seed: int) -> tuple[dict[str, RunOutcome], list[str]]:
    """Fork one mid-run snapshot into a same-policy and an EDD world (common numbers)."""
    config = case.arms["parent"]
    lots = len(config.lots)
    parent = build(config, seed)
    drive(parent.kernel, all_completed(parent.publisher, lots), until=FORK_AT)
    snapshot = capture_world_snapshot(
        world_id=config.world_id,
        snapshot_id=f"rv-12-{seed}",
        kernel=parent.kernel,
        facility=parent.facility,
        facility_config=config,
    )
    history = documents(parent.publisher)
    drive(parent.kernel, all_completed(parent.publisher, lots))
    baseline = evaluate(config, seed, documents(parent.publisher), parent.facility)

    outcomes = {"parent": baseline}
    failures: list[str] = []
    done = sum(1 for e in history if e["kind"] == "LOT_COMPLETED")
    policies: tuple[tuple[str, Provider], ...] = (("same_policy", fifo), ("edd", edd))
    for name, provider in policies:
        publisher = ListPublisher()
        world = fork_isolated_world(
            snapshot,
            fork_world_id=f"{config.world_id}-{name}-{seed}",
            provider=provider(),
            publisher=publisher,
        )
        drive(world.kernel, all_completed(publisher, lots - done))
        events = history + documents(publisher)
        outcomes[name] = evaluate(world.facility_config, seed, events, world.facility)
        if name == "same_policy" and record_keys(world.kernel.records()) != record_keys(
            parent.kernel.records()
        ):
            failures.append(f"seed={seed}: SAME_POLICY_FORK_DIVERGED")
    verify_world_snapshot(snapshot)
    if documents(parent.publisher)[: len(history)] != history:
        failures.append(f"seed={seed}: PARENT_HISTORY_CHANGED")
    return outcomes, failures


def run_case(case: RealismCase, spec: SimulationValidationSpec) -> CaseResult:
    if case.unsupported is not None:
        return CaseResult(
            case.case_id,
            case.title,
            "UNSUPPORTED",
            case.dimensions,
            (),
            (case.unsupported,),
            (),
            {},
        )
    seeds = spec.seed_set if case.stochastic else spec.seed_set[:1]
    runs: dict[str, list[RunOutcome]] = {}
    failures: list[str] = []
    for seed in seeds:
        outcomes: dict[str, RunOutcome] = {}
        if case.case_id == "RV-12":
            try:
                outcomes, fork_failures = _fork_run(case, seed)
                failures.extend(fork_failures)
            except SimulatorError as exc:
                failures.append(f"seed={seed}: FORK_FAILED: {exc}")
        else:
            for arm, config in case.arms.items():
                outcomes[arm] = execute(config, seed, case.provider(arm))
        for arm, outcome in outcomes.items():
            runs.setdefault(arm, []).append(outcome)
            failures.extend(_run_failures(arm, outcome))
        kpis = {arm: o.kpi for arm, o in outcomes.items() if o.kpi is not None}
        if case.hard is not None and len(kpis) == len(case.arms):
            failures.extend(f"seed={seed}: {v}" for v in case.hard(kpis))
    if not case.stochastic:
        for arm, config in case.arms.items():
            again = execute(config, seeds[0], case.provider(arm))
            if again.events_sha256 != runs[arm][0].events_sha256:
                failures.append(f"{arm}: NOT_REPRODUCIBLE")

    relations: list[dict[str, Any]] = []
    for relation in case.relations:
        differences: list[float] = []
        if not failures:
            for index, _ in enumerate(seeds):
                (high_arm, high), (low_arm, low) = relation.high, relation.low
                a, b = runs[high_arm][index].kpi, runs[low_arm][index].kpi
                assert a is not None and b is not None  # no failures
                differences.append(high(a) - low(b))
        if not differences:
            relations.append({"name": relation.name, "holds": None})
            continue
        if case.stochastic:
            mean, lower, upper = interval(differences)
        else:
            mean = lower = upper = differences[0]
        holds = lower > 0
        relations.append(
            {
                "name": relation.name,
                "rule": "EXPLORATORY",
                "holds": holds,
                "mean_paired_difference": round(mean, 6),
                "ci95": [round(lower, 6), round(upper, 6)],
                "seeds_with_expected_sign": sum(d > 0 for d in differences),
                "replications": len(differences),
            }
        )
        if not holds:
            failures.append(f"RELATION_NOT_OBSERVED: {relation.name}")
    return CaseResult(
        case.case_id,
        case.title,
        _disposition(failures, case.limitations),
        case.dimensions,
        tuple(failures),
        case.limitations,
        tuple(relations),
        {arm: tuple(items) for arm, items in runs.items()},
    )


PARAMETER_EVIDENCE = {
    "release times, lot counts, machine counts, outage windows": "EXPERIMENTAL_CONTROL",
    "processing means, MTBF, MTTR, degradation count": "ABSTRACT_NORMALIZED",
    "model constants: +/-25% uniform duration, health factor and defect uplift": (
        "DOMAIN_ASSUMPTION"
    ),
}

LIMITATIONS = (
    "No approved calibration or validation reference set, ParameterRegistry or "
    "literature source: no reference comparison was made.",
    "The operational model has no serialized components (RL-1 concept).",
    "Cold-start terminating runs only; no steady-state or Little's Law claim.",
    "Sensitivity is one-factor paired arms; no structured multi-factor design.",
    "No distribution comparison: there is no reference distribution.",
    "No governed ReleaseManifest or EnvironmentManifest identity.",
)

UNSUPPORTED_CLAIMS = (
    "RL-3 literature/public-evidence calibration",
    "RL-4 or any real-factory validation",
    "BENCH-SIMVAL-001, E2E-01 or REPRO-NONOWNER-001 satisfied",
    "Strong RQ-2 claim; DEP-049 remains unsatisfied",
)


@dataclass(frozen=True)
class SimulationValidationRun:
    validation_run_id: str
    spec: SimulationValidationSpec
    identity: Mapping[str, Any]
    cases: tuple[CaseResult, ...]

    @property
    def result(self) -> str:
        if any(c.disposition == "FAIL" for c in self.cases):
            return "FAIL"
        return "CHECKS_MET_WITH_LIMITATIONS"

    def report(self) -> dict[str, Any]:
        """The RealismReport document; failed and unsupported cases are kept."""
        dimensions: dict[str, dict[str, str]] = {}
        for case in self.cases:
            for name in case.dimensions:
                dimensions.setdefault(name, {})[case.case_id] = case.disposition
        for absent in ("statistical", "scale", "causal"):
            dimensions.setdefault(absent, {})
        # RL-0 is mechanics only: invariants and determinism, not relationships.
        # Every other failure, including a fork that never ran, blocks RL-0.
        clean = all(
            f.startswith("RELATION_NOT_OBSERVED")
            for c in self.cases
            for f in c.failures
        )
        return {
            "report": "RealismReport",
            "validation_run_id": self.validation_run_id,
            "spec": {
                name: getattr(self.spec, name)
                for name in self.spec.__dataclass_fields__
            },
            "identity": dict(self.identity),
            "evidence_status": "EXPLORATORY_ABSTRACT_TEST",
            "result": None,  # no canonical result without frozen criteria
            "exploratory_outcome": self.result,
            "realism_level": "RL-0" if clean else "NONE",
            "rl3_target": "NOT_MET",
            "bench_simval_001": "NOT_MET",
            "dep_049": "NOT_MET",
            "parameter_evidence_classes": PARAMETER_EVIDENCE,
            "fidelity_dimensions": dimensions,
            "cases": [case.to_document() for case in self.cases],
            "reference_comparisons": [],
            "validation_failures": [
                f"{c.case_id}: {f}" for c in self.cases for f in c.failures
            ],
            "limitations": list(LIMITATIONS),
            "unsupported_claims": list(UNSUPPORTED_CLAIMS),
        }


def validate(
    validation_run_id: str,
    identity: Mapping[str, Any],
    spec: SimulationValidationSpec | None = None,
) -> SimulationValidationRun:
    """Run the whole suite once."""
    if not validation_run_id.strip():
        raise InvalidConfigurationError("a validation run id is required")
    chosen = spec or SimulationValidationSpec()
    cases = [run_micro(case) for case in MICRO_CASES]
    cases.extend(run_case(case, chosen) for case in REALISM_CASES)
    return SimulationValidationRun(validation_run_id, chosen, identity, tuple(cases))
