"""WP-SIM-009 realism suite. Local unit evidence, not BENCH-SIMVAL-001."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from manufacturing_simulator.errors import InvalidConfigurationError, InvalidSeedError
from manufacturing_simulator.realism import __main__ as cli
from manufacturing_simulator.realism import report
from manufacturing_simulator.realism.cases import MICRO_CASES, REALISM_CASES
from manufacturing_simulator.realism.kpi import KpiTraceError, recalculate
from manufacturing_simulator.realism.runner import evaluate, execute

SPEC = report.SimulationValidationSpec()
MICRO = {case.case_id: case for case in MICRO_CASES}
CASES = {case.case_id: case for case in REALISM_CASES}


def event(kind: str, time: int, **attributes: str) -> dict[str, Any]:
    return {"kind": kind, "time": time, "attributes": attributes}


def lot_events(lot: str, released: int, start: int, stop: int) -> list[dict[str, Any]]:
    on = {"lot_id": lot, "machine_id": "M1", "route_step": "V1"}
    return [
        event("LOT_RELEASED", released, lot_id=lot),
        event("LOT_QUEUED", released, lot_id=lot, route_step="V1"),
        event("DISPATCH_STARTED", start, **on),
        event("PROCESS_COMPLETED", stop, **on),
        event("LOT_COMPLETED", stop, lot_id=lot),
    ]


def test_recalculator_matches_a_hand_computed_trace() -> None:
    # One lot, released 2, starts 4, machine down 5..8, completes 10, due 7.
    events = lot_events("L1", 2, 4, 10)
    events[3:3] = [
        event("EQUIPMENT_FAILED", 5, machine_id="M1"),
        event("EQUIPMENT_REPAIRED", 8, machine_id="M1"),
    ]
    kpi = recalculate(events, machine_ids=["M1"], due_at={"L1": 7}, end=10)
    (machine,), (lot,) = kpi.machines, kpi.lots
    assert (machine.busy_time, machine.downtime) == (3, 3)
    assert (machine.utilization, machine.availability) == (0.3, 0.7)
    assert (lot.cycle_time, lot.queue_time, lot.tardiness) == (8, 2, 3)
    assert (kpi.throughput, kpi.mean_wip, kpi.peak_wip) == (0.1, 0.8, 1)
    assert kpi.mean_wip_between(0, 4) == 0.5


@pytest.mark.parametrize(
    "corrupt",
    [
        lambda e: e[1:],  # completion history without a release
        lambda e: [e[0], e[1], e[3]],  # completed without a start
        lambda e: [e[0], e[0]],  # released twice
        lambda e: list(reversed(e)),  # time goes backwards
        lambda e: [*e[:3], event("MAINTENANCE_COMPLETED", 4, machine_id="M1")],
        lambda e: [event("EQUIPMENT_FAILED", 0, machine_id="ZZ")],
    ],
)
def test_impossible_traces_are_rejected(corrupt: Any) -> None:
    with pytest.raises(KpiTraceError):
        recalculate(
            corrupt(lot_events("L1", 0, 1, 5)), machine_ids=["M1"], due_at={}, end=5
        )


def test_capacity_breach_is_rejected() -> None:
    events = sorted(
        lot_events("L1", 0, 0, 5) + lot_events("L2", 0, 1, 6), key=lambda e: e["time"]
    )
    with pytest.raises(KpiTraceError, match="capacity"):
        recalculate(events, machine_ids=["M1"], due_at={}, end=6)


@pytest.mark.parametrize("case_id", sorted(MICRO))
def test_microcase_matches_its_hand_derived_answer(case_id: str) -> None:
    result = report.run_micro(MICRO[case_id])
    assert (result.disposition, result.failures) == ("CHECKS_MET", ())


def test_rework_adds_two_ticks_of_work_to_the_microcase() -> None:
    reworked = MICRO["V-MICRO-06"].config
    control = replace(reworked, reworks=(), rework_routes=())
    first, second = execute(control, 1).kpi, execute(reworked, 1).kpi
    assert first is not None and second is not None
    assert (first.lots[0].completed_at, second.lots[0].completed_at) == (12, 14)


def test_wrong_expected_answer_fails_and_keeps_the_run() -> None:
    wrong = replace(MICRO["V-MICRO-01"], completions={"L1": 7})
    result = report.run_micro(wrong)
    assert result.disposition == "FAIL"
    assert result.arms["micro"][0].events


@pytest.fixture(scope="module")
def results() -> dict[str, report.CaseResult]:
    return {case.case_id: report.run_case(case, SPEC) for case in REALISM_CASES}


def test_all_fifteen_cases_are_accounted_for(
    results: dict[str, report.CaseResult],
) -> None:
    assert sorted(results) == [f"RV-{n:02d}" for n in range(1, 16)]
    unsupported = [k for k, v in results.items() if v.disposition == "UNSUPPORTED"]
    assert unsupported == ["RV-14"]


@pytest.mark.parametrize("case_id", sorted(set(CASES) - {"RV-14"}))
def test_case_invariants_and_relations_hold(
    results: dict[str, report.CaseResult], case_id: str
) -> None:
    result = results[case_id]
    assert result.failures == ()
    expected_runs = 30 if CASES[case_id].stochastic else 1
    assert all(len(runs) == expected_runs for runs in result.arms.values())


def test_fork_policy_actually_diverges(
    results: dict[str, report.CaseResult],
) -> None:
    arms = results["RV-12"].arms
    assert [r.events_sha256 for r in arms["edd"]] != [
        r.events_sha256 for r in arms["same_policy"]
    ]


def test_replay_is_deterministic_and_seeds_matter() -> None:
    config = CASES["RV-08"].arms["failing"]
    assert execute(config, 3).events_sha256 == execute(config, 3).events_sha256
    assert execute(config, 3).events_sha256 != execute(config, 4).events_sha256


def test_exhausted_budget_is_a_retained_failure() -> None:
    outcome = execute(CASES["RV-02"].arms["nominal"], 1, max_events=50)
    assert not outcome.ok and outcome.events
    assert any(v.startswith("RUN_FAILED") for v in outcome.violations)


def test_corrupt_raw_trace_is_retained_not_dropped() -> None:
    case = MICRO["V-MICRO-02"]
    good = execute(case.config, 1)
    bad = evaluate(case.config, 1, good.events[1:], None)
    assert bad.kpi is None and bad.events == good.events[1:]
    assert bad.violations[0].startswith("TRACE_INVALID")


RELEASE = event("LOT_RELEASED", 0, lot_id="L1")


@pytest.mark.parametrize(
    "malformed",
    [
        None,
        {"time": 0, "attributes": {"lot_id": "L1"}},
        {"kind": "LOT_RELEASED", "attributes": {"lot_id": "L1"}},
        {"kind": "LOT_RELEASED", "time": 0},
        {**RELEASE, "kind": "LOT_TELEPORTED"},
        {**RELEASE, "kind": 7},
        {**RELEASE, "time": "0"},
        {**RELEASE, "time": 0.5},
        {**RELEASE, "time": True},
        {**RELEASE, "time": -1},
        {**RELEASE, "attributes": [("lot_id", "L1")]},
        {**RELEASE, "attributes": {}},
        {**RELEASE, "attributes": {"lot_id": 1}},
        event("HOLD_PLACED", 0),
    ],
)
def test_malformed_events_fail_closed_and_are_retained(malformed: Any) -> None:
    with pytest.raises(KpiTraceError):
        recalculate([malformed], machine_ids=["M1"], due_at={}, end=5)
    case = MICRO["V-MICRO-02"]
    events = (*execute(case.config, 1).events, malformed)
    outcome = evaluate(case.config, 1, events, None)
    assert not outcome.ok and outcome.kpi is None
    assert outcome.events == events
    assert outcome.violations[0].startswith("TRACE_INVALID")


@pytest.mark.parametrize(
    "changes",
    [
        {"realism_profile": "LITERATURE_CALIBRATED"},
        {"reference_sources": ("a paper",)},
        {"seed_set": (1, 2, 3)},
        {"seed_set": tuple(range(61))},
        {"seed_set": (1,) * 30},
    ],
)
def test_unsupported_spec_is_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(InvalidConfigurationError):
        report.SimulationValidationSpec(**changes)


def test_invalid_seed_is_rejected() -> None:
    with pytest.raises(InvalidSeedError):
        report.SimulationValidationSpec(seed_set=(-1, *range(1, 30)))


def test_interval_and_report_keep_failures() -> None:
    assert report.interval([2.0] * 30) == (2.0, 2.0, 2.0)
    wrong = report.run_micro(replace(MICRO["V-MICRO-01"], completions={"L1": 7}))
    document = report.SimulationValidationRun("t", SPEC, {}, (wrong,)).report()
    assert document["result"] is None
    assert document["exploratory_outcome"] == "FAIL"
    assert document["validation_failures"]
    assert [document[k] for k in ("rl3_target", "bench_simval_001", "dep_049")] == [
        "NOT_MET"
    ] * 3
    assert document["reference_comparisons"] == []


@pytest.mark.parametrize(
    ("failure", "level"),
    [
        ("seed=1: FORK_FAILED: boom", "NONE"),
        ("seed=1: PARENT_HISTORY_CHANGED", "NONE"),
        ("completions: expected 7, got 6", "NONE"),
        ("RELATION_NOT_OBSERVED: queue time grows", "RL-0"),
    ],
)
def test_only_an_unobserved_relation_keeps_rl0(failure: str, level: str) -> None:
    failed = replace(report.run_micro(MICRO["V-MICRO-01"]), failures=(failure,))
    document = report.SimulationValidationRun("t", SPEC, {}, (failed,)).report()
    assert document["realism_level"] == level


def _no_validation(*args: Any) -> None:
    raise AssertionError("validation must not start")


@pytest.mark.parametrize("raw", ["out.json", "sub/../out.json"])
def test_cli_rejects_same_report_and_raw_path(
    raw: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "validate", _no_validation)
    monkeypatch.chdir(tmp_path)
    argv = ["--run-id", "x", "--report", str(tmp_path / "out.json"), "--raw", raw]
    with pytest.raises(SystemExit) as stopped:
        cli.main(argv)
    assert stopped.value.code == 2
    assert "must be different files" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("existing", ["report.json", "raw.gz"])
def test_cli_refuses_an_existing_output(
    existing: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "validate", _no_validation)
    (tmp_path / existing).write_bytes(b"keep")
    argv = ["--run-id", "x", "--report", str(tmp_path / "report.json")]
    with pytest.raises(SystemExit) as stopped:
        cli.main([*argv, "--raw", str(tmp_path / "raw.gz")])
    assert stopped.value.code == 2
    assert "refusing to overwrite" in capsys.readouterr().err
    assert (tmp_path / existing).read_bytes() == b"keep"
    assert [path.name for path in tmp_path.iterdir()] == [existing]
