"""Pre-execution guard, uncertain execution, disposition binding and the spec.

Harness self-tests with the TEST-DOUBLE driver; nothing here is E2E-01 evidence.
"""

from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from cap_e2e import records
from cap_e2e.common import HarnessError, Status, read_json
from cap_e2e.gates import (
    GATES,
    SPEC_GATE_COVERAGE,
    STEP_FIELDS,
    compare,
    evaluate,
    formal_refusals,
    verdict,
)
from cap_e2e.preflight import run_preflight
from cap_e2e.records import load_record, note_intervention
from cap_e2e.runner import (
    NO_CONTRACT,
    Observation,
    ProducerUnavailable,
    Stage,
    StepContext,
    steps_for,
)
from cap_e2e.scenario import SCENARIOS, CheckpointSpec, load_checkpoint, load_scenario
from e2e_doubles import ROOT, DoubleDriver, steps
from test_run_and_gates import BOUND, SCENARIO, run, statuses

PROTECTED = {
    "WORKFLOW",
    "HOLD_COMMAND",
    "DISPATCH_COMMAND",
    "DUPLICATE_INPUT",
    "STALE_APPROVAL",
    "REPLAYED_APPROVAL",
}


class Undeclared(DoubleDriver):
    def __getattribute__(self, name: str) -> Any:
        if name == "side_effects":
            raise AttributeError(name)
        return super().__getattribute__(name)


@pytest.mark.parametrize("stage", [Stage.DRY, Stage.FORMAL_A, Stage.FORMAL_C])
@pytest.mark.parametrize("kind", ["declared", "undeclared"])
def test_a_driver_with_side_effects_is_never_run(
    tmp_path: Path, stage: Stage, kind: str
) -> None:
    driver: DoubleDriver = Undeclared()
    if kind == "declared":
        driver = DoubleDriver()
        driver.side_effects = True
    out = run(tmp_path, stage, driver)
    record = load_record(out)
    assert driver.steps_seen == []  # not one call reached the driver
    assert {e["status"] for e in record["steps"]} == {"NOT_EXECUTED"}
    assert all(e["detail"] == NO_CONTRACT for e in record["steps"])
    assert record["disposition"] == "NOT_EXECUTED"


def test_a_delayed_call_is_not_reported_as_a_clean_timeout(tmp_path: Path) -> None:
    release = threading.Event()
    landed: list[str] = []

    class Slow(DoubleDriver):
        def perform(self, step: str, context: StepContext) -> Observation:
            if step == "CONTEXT":
                release.wait(5)
                landed.append("acted after the timeout")
            return super().perform(step, context)

    out = run(tmp_path, Stage.FORMAL_A, Slow(), stage_timeout_s=1)
    record = load_record(out)
    assert statuses(out)["CONTEXT"] == "FAIL"
    assert record["abandoned_calls"] == ["CONTEXT"]
    assert record["disposition"] == "FAIL" and not landed
    release.set()
    for _ in range(50):
        if landed:
            break
        time.sleep(0.02)
    assert landed  # the abandoned call did act after the record was written
    refusals = formal_refusals(load_record(out), "0" * 40)
    assert any("abandoned" in r and "unreconciled" in r for r in refusals)
    assert verdict(evaluate(record, SCENARIO, BOUND, ROOT)) is not Status.PASS


def test_no_clean_run_has_abandoned_calls(tmp_path: Path) -> None:
    assert load_record(run(tmp_path, driver=DoubleDriver()))["abandoned_calls"] == []


def test_a_duplicate_needs_a_first_delivery(tmp_path: Path) -> None:
    driver = DoubleDriver(fail={"HOLD_COMMAND": TimeoutError()})
    out = run(tmp_path, Stage.DRY, driver)
    entries = {e["step"]: e for e in load_record(out)["steps"]}
    assert "DUPLICATE_INPUT" not in driver.steps_seen
    assert entries["DUPLICATE_INPUT"]["status"] == "NOT_EXECUTED"
    assert "first protected delivery" in entries["DUPLICATE_INPUT"]["detail"]


def test_every_protected_step_is_rechecked_when_it_is_reached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def judge(observed: Any, world: str, at: Any) -> str | None:
        calls.append(world)
        return None if len(calls) <= 3 else "the approval is not current"

    monkeypatch.setattr("cap_e2e.runner.refusal", judge)
    driver = DoubleDriver()
    out = run(tmp_path, Stage.FORMAL_A, driver)
    result = statuses(out)
    assert len(calls) == 4  # WORKFLOW, HOLD, DISPATCH and the duplicate
    assert result["DISPATCH_COMMAND"] == "PASS"
    assert result["DUPLICATE_INPUT"] == "NOT_EXECUTED"
    assert "DUPLICATE_INPUT" not in driver.steps_seen


def test_deleting_the_sidecar_cannot_make_a_run_formally_acceptable(
    tmp_path: Path,
) -> None:
    out = run(tmp_path, driver=DoubleDriver())
    note_intervention(out, "operator edited the world over SSH")
    assert load_record(out)["manual_interventions"]
    (out / records.INTERVENTIONS).unlink()
    forgotten = load_record(out)  # the local record cannot remember it
    assert forgotten["manual_interventions"] == []
    refusals = formal_refusals(forgotten, "0" * 40)
    assert any("no trustworthy disposition store" in r for r in refusals)


class FakeStore:
    def __init__(self, result: Any, store_id: str = "fake-store") -> None:
        self.result = result
        self.store_id = store_id

    def interventions(self, run_id: str, record_sha256: str) -> Any:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.mark.parametrize(
    ("result", "registered", "digest", "expect"),
    [
        (("manual patch",), True, "a" * 64, "records an invalidation"),
        (None, True, "a" * 64, "could not be read"),
        (RuntimeError("down"), True, "a" * 64, "could not be read"),
        ((), False, "a" * 64, "no trustworthy disposition store"),
        ((), True, None, "no trustworthy disposition store"),
        ((), True, "a" * 64, None),
    ],
    ids=["invalidated", "unreadable", "raises", "unregistered", "no digest", "clean"],
)
def test_only_a_registered_store_that_reads_clean_lifts_the_refusal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    result: Any,
    registered: bool,
    digest: str | None,
    expect: str | None,
) -> None:
    record = load_record(run(tmp_path, driver=DoubleDriver()))
    store = FakeStore(result)
    if registered:
        monkeypatch.setitem(
            records.REAL_DISPOSITION_STORES, store.store_id, lambda: store
        )
    texts = [
        r
        for r in formal_refusals(record, "0" * 40, store, digest)
        if "disposition" in r
    ]
    if expect is None:
        assert texts == []
    else:
        assert len(texts) == 1 and expect in texts[0]


def test_the_checkpoint_spec_is_complete_consistent_and_not_yet_frozen() -> None:
    spec = load_checkpoint(SCENARIO)
    document = spec.document
    assert document["freeze_status"] == "NOT_FROZEN"
    assert len(document["prohibited_bypasses"]) == 13
    assert len(document["acceptance_gates"]) == 22
    assert document["expected_invariants"]["evaluator_only"] is True
    assert document["stage_timeout_policy"]["guardrail_is_final_slo"] is False
    findings, _ = run_preflight(SCENARIO, _bindings(), ROOT, spec=spec)
    found = {f.check: f.status for f in findings}
    assert found["checkpoint.consistency"] is Status.PASS
    assert found["checkpoint.frozen"] is Status.UNAVAILABLE
    assert found["environment.clean_reset"] is Status.UNAVAILABLE
    assert run_preflight(SCENARIO, _bindings(), ROOT)[0][0].check == "checkpoint.spec"


def _bindings() -> dict[str, Any]:
    return {
        "schema": "cap.e2e-bindings/v1",
        "environment_id": "INTEGRATION",
        "release_manifest": None,
        "deployment_record": None,
        "environment_manifest": None,
        "stage_timeout_s": 60,
        "approval_timeout_s": 60,
        "producers": {},
        "oracle_denied_credential_refs": {
            "vision": None,
            "ai": None,
            "scheduler": None,
        },
    }


def test_a_spec_naming_unknown_things_or_another_scenario_is_rejected(
    tmp_path: Path,
) -> None:
    path = SCENARIOS / "E2E-CHECKPOINT-01.v1.json"
    document = json.loads(path.read_text("utf-8"))
    odd = copy.deepcopy(document)
    odd["required_services"].append("quantum_oven")
    odd["required_contracts"].append("nobody.contract.v1")
    other = tmp_path / "odd.json"
    other.write_text(json.dumps(odd))
    findings, _ = run_preflight(
        SCENARIO, _bindings(), ROOT, spec=load_checkpoint(SCENARIO, other)
    )
    bad = next(f for f in findings if f.check == "checkpoint.consistency")
    assert bad.status is Status.FAIL
    assert "quantum_oven" in bad.detail and "nobody.contract.v1" in bad.detail
    wrong = copy.deepcopy(document)
    wrong["scenario"]["version"] = 2
    other.write_text(json.dumps(wrong))
    with pytest.raises(HarnessError):
        load_checkpoint(SCENARIO, other)
    missing = {k: v for k, v in document.items() if k != "negative_tests"}
    other.write_text(json.dumps(missing))
    with pytest.raises(HarnessError):
        load_checkpoint(SCENARIO, other)


@pytest.mark.parametrize(
    "missing",
    [
        "scheduler.schedule-validation-evidence.v1",
        "simulator.dispatch-intake.v1",
    ],
)
def test_checkpoint_rejects_omitted_producer_contract(
    tmp_path: Path, missing: str
) -> None:
    document = json.loads((SCENARIOS / "E2E-CHECKPOINT-01.v1.json").read_text("utf-8"))
    document["required_contracts"].remove(missing)
    path = tmp_path / "incomplete-checkpoint.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    findings, _ = run_preflight(
        SCENARIO, _bindings(), ROOT, spec=load_checkpoint(SCENARIO, path)
    )
    finding = next(item for item in findings if item.check == "checkpoint.consistency")
    assert finding.status is Status.FAIL
    assert missing in finding.detail


def test_the_spec_keeps_expected_outcomes_evaluator_only() -> None:
    text = (SCENARIOS / "E2E-CHECKPOINT-01.v1.json").read_text("utf-8")
    evaluator = read_json(SCENARIOS / "E2E-SCENARIO-01.v1.evaluator.json")
    alternative = evaluator["allowed_recovery_alternatives"][0]
    assert alternative["dispatch_equipment_id"] not in text
    assert "DEFECT_CANDIDATES" not in text


def nulled(path: tuple[str, ...]) -> dict[str, Any]:
    context = StepContext({}, Stage.DRY, "world-1", "INC-1", {}, 1)
    data = steps(context)[path[0]]
    cursor: Any = data
    for key in path[1:-1]:
        cursor = cursor[key]
    cursor[path[-1]] = None
    return {path[0]: data}


@pytest.mark.parametrize("field", sorted(STEP_FIELDS), ids=sorted(STEP_FIELDS))
def test_every_bundle_field_is_required(tmp_path: Path, field: str) -> None:
    out = run(tmp_path, driver=DoubleDriver(nulled(STEP_FIELDS[field])))
    found = {
        g.name: g.status for g in evaluate(load_record(out), SCENARIO, BOUND, ROOT)
    }
    assert found["evidence_bundle"] is not Status.PASS


@pytest.mark.parametrize(
    "change",
    [
        {"APPROVAL": {"approval_ui_ready_at": "2000-01-01T00:00:00+00:00"}},
        {"APPROVAL": {"proposal_ready_at": None}},
        {"APPROVAL": {"approval_submitted_at": "2026-01-01T00:00:00"}},
        {"WORKFLOW": {"resumed_at": "2000-01-01T00:00:00+00:00"}},
        {"WORKFLOW": {"resumed_at": "later"}},
    ],
    ids=[
        "ui before proposal",
        "missing mark",
        "naive mark",
        "resumed first",
        "garbage",
    ],
)
def test_approval_time_must_be_measured_in_order(
    tmp_path: Path, change: dict[str, Any]
) -> None:
    out = run(tmp_path, driver=DoubleDriver(change))
    found = {
        g.name: g.status for g in evaluate(load_record(out), SCENARIO, BOUND, ROOT)
    }
    assert found["approval_timing"] is not Status.PASS


def test_a_clean_run_passes_the_new_gates(tmp_path: Path) -> None:
    out = run(tmp_path, driver=DoubleDriver())
    found = {
        g.name: g.status for g in evaluate(load_record(out), SCENARIO, BOUND, ROOT)
    }
    assert found["approval_timing"] is Status.PASS
    assert found["evidence_bundle"] is Status.PASS
    assert (
        found["hitl"] is Status.PASS and found["independent_validator"] is Status.PASS
    )
    assert load_scenario().document["freeze_status"] == "NOT_FROZEN"


@pytest.mark.parametrize("failing", ["WORKFLOW", "HOLD_COMMAND", "DISPATCH_COMMAND"])
def test_an_approval_negative_is_not_the_approvals_first_use(
    tmp_path: Path, failing: str
) -> None:
    driver = DoubleDriver(fail={failing: ProducerUnavailable()})
    out = run(tmp_path, Stage.DRY, driver)
    entries = {e["step"]: e for e in load_record(out)["steps"]}
    for step in ("STALE_APPROVAL", "REPLAYED_APPROVAL"):
        assert step not in driver.steps_seen
        assert entries[step]["status"] == "NOT_EXECUTED"
        assert "used for real" in entries[step]["detail"]


def test_the_spec_is_bound_to_the_run_and_to_the_comparison(tmp_path: Path) -> None:
    record = load_record(run(tmp_path, driver=DoubleDriver()))
    spec = load_checkpoint(SCENARIO)
    assert record["checkpoint_spec"] == spec.identity()
    assert not any(
        "differs" in r for r in formal_refusals(record, "0" * 40, None, None, spec)
    )
    edited = copy.deepcopy(spec.document)
    edited["version"] = 2
    changed = CheckpointSpec(edited)
    assert any(
        "differs from the one the run used" in r
        for r in formal_refusals(record, "0" * 40, None, None, changed)
    )
    unrecorded = {**record, "checkpoint_spec": None}
    assert any(
        "not frozen when the run started" in r
        for r in formal_refusals(unrecorded, "0" * 40, None, None, spec)
    )
    first = {**record, "stage": "FORMAL_A"}
    second = {**record, "stage": "FORMAL_B", "world_id": "world-2"}
    second["checkpoint_spec"] = {**spec.identity(), "sha256": "f" * 64}
    assert compare(first, second).status is Status.FAIL


def test_every_acceptance_gate_of_the_spec_has_a_judge() -> None:
    spec = load_checkpoint(SCENARIO).document
    assert set(SPEC_GATE_COVERAGE) == set(spec["acceptance_gates"])
    judges = {name for name, _ in GATES} | {"preflight", "compare"}
    assert set(SPEC_GATE_COVERAGE.values()) <= judges
    assert {
        "DUPLICATE_INPUT",
        "STALE_APPROVAL",
        "REPLAYED_APPROVAL",
        "ORACLE_NEGATIVE",
    } == set(spec["negative_tests"])
    assert set(spec["negative_tests"]) <= set(steps_for(Stage.DRY))
