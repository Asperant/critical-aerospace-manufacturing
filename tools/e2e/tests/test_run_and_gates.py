"""Runner, record integrity, gates and comparison (harness self-tests only).

Every run here uses the TEST-DOUBLE driver. These tests show that the harness checks
what it claims to check; they are not E2E-01 evidence of any kind.
"""

from __future__ import annotations

import json
import shutil
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from cap_e2e.common import HarnessError, Status
from cap_e2e.gates import (
    compare,
    evaluate,
    formal_refusals,
    semantic_outcome,
    verdict,
)
from cap_e2e.preflight import Finding
from cap_e2e.records import load_record, note_intervention
from cap_e2e.runner import (
    REAL_DRIVERS,
    Observation,
    ProducerUnavailable,
    RunIdentity,
    Stage,
    StepContext,
    run_stage,
    steps_for,
)
from cap_e2e.scenario import Evaluator, load_checkpoint, load_evaluator, load_scenario
from e2e_doubles import ANOMALY, ROOT, DoubleDriver, moment, plan

SCENARIO = load_scenario()
EXPECTED = load_evaluator(SCENARIO)
# The anomaly class is not bound yet; the self-tests bind a test-only value.
BOUND = Evaluator({**EXPECTED.document, "anomaly_class": ANOMALY})
PASSING = [Finding("all", Status.PASS, "test only")]


IDENTITY = RunIdentity(
    release={
        "release_id": "REL-000000000000-1",
        "commit": "0" * 40,
        "manifest_sha256": "1" * 64,
    },
    environment_id="INTEGRATION",
    environment_manifest_sha256="3" * 64,
    service_versions=[{"name": "svc", "digest": "sha256:" + "4" * 64}],
    contract_catalog={"digest": "sha256:" + "5" * 64, "contracts": 1},
    bindings_sha256="2" * 64,
    runner_commit="0" * 40,
    runner_tree_clean=True,
    checkpoint_spec=load_checkpoint(SCENARIO).identity(),
)


def run(
    tmp_path: Path,
    stage: Stage = Stage.FORMAL_C,
    driver: Any = None,
    *,
    findings: list[Finding] | None = None,
    world: str = "world-1",
    name: str = "run",
    stage_timeout_s: int = 30,
) -> Path:
    out = tmp_path / name
    run_stage(
        stage,
        SCENARIO,
        PASSING if findings is None else findings,
        out,
        driver=driver,
        world_id=world,
        identity=IDENTITY,
        stage_timeout_s=stage_timeout_s,
        approval_timeout_s=60,
    )
    return out


def statuses(out: Path) -> dict[str, str]:
    return {e["step"]: e["status"] for e in load_record(out)["steps"]}


def gates(out: Path) -> dict[str, Status]:
    found = evaluate(load_record(out), SCENARIO, BOUND, ROOT)
    return {gate.name: gate.status for gate in found}


def test_without_a_real_driver_nothing_executes(tmp_path: Path) -> None:
    out = run(tmp_path, driver=None)
    assert set(statuses(out).values()) == {"NOT_EXECUTED"}
    assert load_record(out)["disposition"] == "NOT_EXECUTED"
    assert REAL_DRIVERS == {}


def test_a_formal_stage_never_starts_on_an_incomplete_preflight(
    tmp_path: Path,
) -> None:
    driver = DoubleDriver()
    gap = [Finding("producer.ai_triage", Status.UNAVAILABLE, "missing")]
    out = run(tmp_path, Stage.FORMAL_A, driver, findings=gap)
    assert driver.seen == [] and set(statuses(out).values()) == {"NOT_EXECUTED"}
    dry = run(tmp_path, Stage.DRY, driver, findings=gap, name="dry")
    assert set(statuses(dry).values()) == {"PASS"}  # a dry run is feedback


def test_a_run_directory_is_never_overwritten(tmp_path: Path) -> None:
    run(tmp_path, driver=DoubleDriver())
    with pytest.raises(FileExistsError):
        run(tmp_path, driver=DoubleDriver())


def test_the_driver_never_sees_evaluator_expectations(tmp_path: Path) -> None:
    driver = DoubleDriver()
    run(tmp_path, driver=driver)
    sent = json.dumps(driver.seen[0].scenario)
    for secret in ("dispatch_equipment_id", "held_lot_id", "anomaly_class"):
        assert secret not in sent
    assert driver.seen[0].scenario == SCENARIO.document


@pytest.mark.parametrize(
    ("error", "status", "kind"),
    [
        (TimeoutError("token=abc"), "FAIL", "TIMEOUT"),
        (ProducerUnavailable("https://u:pw@host"), "UNAVAILABLE", "PRODUCER_"),
        (RuntimeError("password=hunter2"), "FAIL", "DRIVER_ERROR:RuntimeError"),
    ],
)
def test_failures_are_classified_without_recording_exception_text(
    tmp_path: Path, error: Exception, status: str, kind: str
) -> None:
    out = run(tmp_path, driver=DoubleDriver(fail={"VISION_OBSERVATION": error}))
    entries = load_record(out)["steps"]
    failed = next(e for e in entries if e["step"] == "VISION_OBSERVATION")
    assert failed["status"] == status and failed["failure_class"].startswith(kind)
    assert statuses(out)["TRACE"] == "NOT_EXECUTED"  # formal stops at the failure
    text = (out / "record.json").read_text()
    for leaked in ("hunter2", "token=abc", "pw@host"):
        assert leaked not in text


def test_a_dry_run_continues_to_classify_every_failure(tmp_path: Path) -> None:
    driver = DoubleDriver(
        fail={
            "COMMAND_CENTER": RuntimeError(),
            "SIMULATED_EXECUTION": ProducerUnavailable(),
        }
    )
    out = run(tmp_path, Stage.DRY, driver)
    result = statuses(out)
    assert result["COMMAND_CENTER"] == "FAIL"
    assert result["SIMULATED_EXECUTION"] == "UNAVAILABLE"
    assert result["TRACE"] == "PASS"


@pytest.mark.parametrize("missing", ["PLAN_VALIDATION", "APPROVAL"])
def test_protected_steps_are_not_driven_without_validation_and_approval(
    tmp_path: Path, missing: str
) -> None:
    driver = DoubleDriver(fail={missing: ProducerUnavailable()})
    out = run(tmp_path, Stage.DRY, driver)
    result = statuses(out)
    for step in ("WORKFLOW", "HOLD_COMMAND", "DISPATCH_COMMAND"):
        assert result[step] == "NOT_EXECUTED", step
    assert not {"WORKFLOW", "HOLD_COMMAND"} & set(driver.steps_seen)


def test_a_failed_preflight_blocks_even_a_dry_run(tmp_path: Path) -> None:
    driver = DoubleDriver()
    wrong = [Finding("environment.id", Status.FAIL, "wrong target")]
    out = run(tmp_path, Stage.DRY, driver, findings=wrong)
    assert driver.seen == [] and set(statuses(out).values()) == {"NOT_EXECUTED"}


def test_a_hanging_driver_is_bounded_and_stops_the_run(tmp_path: Path) -> None:
    release = threading.Event()

    class Hanging(DoubleDriver):
        def perform(self, step: str, context: StepContext) -> Observation:
            if step == "CONTEXT":
                release.wait(30)
            return super().perform(step, context)

    out = run(tmp_path, Stage.DRY, Hanging(), stage_timeout_s=1)
    release.set()
    entries = load_record(out)["steps"]
    hung = next(e for e in entries if e["step"] == "CONTEXT")
    assert hung["failure_class"] == "TIMEOUT"
    assert statuses(out)["TRIAGE_PROPOSAL"] == "NOT_EXECUTED"
    assert load_record(out)["timeouts"] == {"stage_s": 1, "approval_s": 60}


def test_a_later_intervention_invalidates_without_rewriting_the_record(
    tmp_path: Path,
) -> None:
    out = run(tmp_path, driver=DoubleDriver())
    before = (out / "record.json").read_bytes()
    note_intervention(out, "operator edited the world over SSH")
    assert (out / "record.json").read_bytes() == before
    record = load_record(out)
    assert record["manual_interventions"] == ["operator edited the world over SSH"]
    assert any("manual" in r for r in formal_refusals(record, "0" * 40))
    with pytest.raises(HarnessError):
        note_intervention(out, "  ")


def test_an_unidentified_environment_leaves_the_evidence_bundle_open(
    tmp_path: Path,
) -> None:
    record = load_record(run(tmp_path, driver=DoubleDriver()))
    unnamed = {**record, "environment_manifest_sha256": None}
    found = evaluate(unnamed, SCENARIO, BOUND, ROOT)
    assert found[-1].name == "evidence_bundle"
    assert found[-1].status is Status.NOT_EXECUTED
    assert any("EnvironmentManifest" in r for r in formal_refusals(unnamed, "0" * 40))


def test_secret_looking_values_are_redacted_before_they_are_stored(
    tmp_path: Path,
) -> None:
    change = {"CONTEXT": {"api_key": "SECRET-1", "nested": [{"password": "SECRET-2"}]}}
    out = run(tmp_path, driver=DoubleDriver(change))
    stored = "".join(p.read_text() for p in out.rglob("*.json"))
    assert "SECRET-1" not in stored and "SECRET-2" not in stored
    assert "[REDACTED]" in stored


@pytest.mark.parametrize(
    "tamper",
    [
        "record",
        "disposition_only",
        "raw",
        "raw_spacing",
        "extra",
        "missing",
        "no_raw_dir",
    ],
)
def test_a_changed_or_partial_record_is_refused(tmp_path: Path, tamper: str) -> None:
    out = run(tmp_path, driver=DoubleDriver())
    raw = sorted((out / "raw").iterdir())
    if tamper == "record":
        path = out / "record.json"
        path.write_text(path.read_text().replace("world-1", "world-9"))
    elif tamper == "disposition_only":  # only the record hash can see this
        path = out / "record.json"
        path.write_text(path.read_text().replace('"PASS"\n}', '"FAIL"\n}'))
    elif tamper == "raw":
        raw[0].write_text("{}")
    elif tamper == "raw_spacing":  # same JSON, other bytes: only the raw hash
        raw[0].write_text(raw[0].read_text() + " ")
    elif tamper == "extra":
        (out / "raw" / "99-EXTRA.json").write_text("{}")
    elif tamper == "missing":
        raw[0].unlink()
    else:
        shutil.rmtree(out / "raw")
    with pytest.raises((HarnessError, FileNotFoundError)):
        load_record(out)


def test_consistent_observations_pass_the_gates_but_are_never_formal(
    tmp_path: Path,
) -> None:
    out = run(tmp_path, driver=DoubleDriver())
    assert verdict(evaluate(load_record(out), SCENARIO, BOUND, ROOT)) is Status.PASS
    refusals = formal_refusals(load_record(out), "0" * 40)
    assert refusals[:2] == [
        "not produced by a registered real driver",
        "the scenario is not frozen",
    ]
    assert any("disposition store" in r for r in refusals)
    assert any("not frozen when the run started" in r for r in refusals)
    assert any("differs from the one the run used" in r for r in refusals)
    assert len(refusals) == 5
    unbound = evaluate(load_record(out), SCENARIO, EXPECTED, ROOT)
    vision = next(g for g in unbound if g.name == "vision")
    assert vision.status is Status.NOT_EXECUTED  # no anomaly class is bound yet


def with_command(step: str, **changes: Any) -> dict[str, Any]:
    name = "place-hold" if step == "HOLD_COMMAND" else "dispatch"
    lot = "LOT-A" if step == "HOLD_COMMAND" else "LOT-B"
    from e2e_doubles import command

    value = command(name, "world-1", lot, "99999999-9999-4999-8999-999999999999")
    value.update(changes)
    return {step: {"command": value}}


BROKEN: list[tuple[str, str, dict[str, Any]]] = [
    ("stale world", "world", {"INIT_WORLD": {"fresh": False}}),
    ("other seed", "world", {"INIT_WORLD": {"seed": 1}}),
    ("injected label", "vision", {"INSPECTION_ARTIFACT": {"defect": True}}),
    ("other artifact", "vision", {"INSPECTION_ARTIFACT": {"sha256": "b" * 64}}),
    ("no evidence", "ai_authority", {"TRIAGE_PROPOSAL": {"evidence_refs": []}}),
    ("ai mutates", "ai_authority", {"TRIAGE_PROPOSAL": {"mutations": ["x"]}}),
    (
        "same validator",
        "independent_validator",
        {"PLAN_VALIDATION": {"validator_identity": "development-fixture"}},
    ),
    ("auto approval", "hitl", {"APPROVAL": {"automated": True}}),
    ("self approval", "hitl", {"APPROVAL": {"approver_id": "ai-service"}}),
    ("other revision", "hitl", {"APPROVAL": {"proposal_revision": "p-rev-1"}}),
    ("expired", "hitl", {"APPROVAL": {"expires_at": moment(-5)}}),
    ("no temporal", "workflow", {"WORKFLOW": {"engine": "script"}}),
    ("ack only", "core_and_execution", {"HOLD_VERIFIED": {"state": "ACCEPTED"}}),
    (
        "wrong command",
        "core_and_execution",
        with_command("DISPATCH_COMMAND", resource_id="CNC-5AX-01"),
    ),
    ("direct twin", "twin_and_ui", {"TWIN_PROJECTION": {"source": "core_query"}}),
    ("twin frozen", "twin_and_ui", {"TWIN_PROJECTION": {"final_revision": 1}}),
    ("timeline", "twin_and_ui", {"COMMAND_CENTER": {"timeline": ["plan"]}}),
    ("duplicate", "idempotency", {"DUPLICATE_INPUT": {"effects_after": 3}}),
    ("stale accepted", "replay_safety", {"STALE_APPROVAL": {"rejected": False}}),
    ("replay effect", "replay_safety", {"REPLAYED_APPROVAL": {"mutations": ["x"]}}),
    (
        "oracle open",
        "oracle_isolation",
        {
            "ORACLE_NEGATIVE": {
                "attempts": [
                    {"role": "vision", "denied": True},
                    {"role": "ai", "denied": False},
                ]
            }
        },
    ),
    (
        "direct db",
        "authority",
        {
            "MUTATION_AUDIT": {
                "mutations": [{"actor": "automation", "command_id": None}]
            }
        },
    ),
    ("trace gap", "tracing", {"TRACE": {"services": ["core"]}}),
    ("malformed", "hitl", {"APPROVAL": {"approved_at": "yesterday"}}),
    ("other world", "hitl", {"APPROVAL": {"world_id": "world-9"}}),
    ("stale proposal", "hitl", {"TRIAGE_PROPOSAL": {"state_revision": "old"}}),
    (
        "late command",
        "hitl",
        {"HOLD_COMMAND": {"issued_at": moment(90)}},
    ),
    ("no recheck", "workflow", {"WORKFLOW": {"freshness_checked_revision": "old"}}),
    (
        "not automation",
        "core_and_execution",
        {"DISPATCH_COMMAND": {"issued_by": "scheduler"}},
    ),
    (
        "other workflow",
        "core_and_execution",
        {"HOLD_COMMAND": {"workflow_run_id": "wf-9"}},
    ),
]


@pytest.mark.parametrize(("name", "gate", "change"), BROKEN, ids=[b[0] for b in BROKEN])
def test_each_violation_fails_its_gate(
    tmp_path: Path, name: str, gate: str, change: dict[str, Any]
) -> None:
    out = run(tmp_path, driver=DoubleDriver(change))
    assert gates(out)[gate] is Status.FAIL, name


def test_a_development_fixture_plan_is_not_a_computed_plan(tmp_path: Path) -> None:
    from e2e_doubles import plan

    fixture_plan = plan("world-1")
    fixture_plan["generation"]["kind"] = "DEVELOPMENT_FIXTURE"
    out = run(tmp_path, driver=DoubleDriver({"RECOVERY_PLAN": {"plan": fixture_plan}}))
    assert gates(out)["scheduler"] is Status.FAIL


def test_only_runs_with_approval_negatives_are_checked_for_replay(
    tmp_path: Path,
) -> None:
    assert "STALE_APPROVAL" not in steps_for(Stage.FORMAL_A)
    out = run(tmp_path, Stage.FORMAL_A, DoubleDriver())
    assert "replay_safety" not in gates(out)


def test_runs_a_and_b_compare_by_meaning_not_by_identifiers(tmp_path: Path) -> None:
    other_ids = {
        "WORKFLOW": {"workflow_run_id": "wf-2"},
        "TWIN_PROJECTION": {"initial_revision": 40, "final_revision": 47},
    }
    a = load_record(run(tmp_path, Stage.FORMAL_A, DoubleDriver(), name="a"))
    b = load_record(
        run(
            tmp_path,
            Stage.FORMAL_B,
            DoubleDriver(other_ids),
            world="world-2",
            name="b",
        )
    )
    assert a["run_id"] != b["run_id"]
    assert semantic_outcome(a) == semantic_outcome(b)
    assert compare(a, b).status is Status.PASS

    reused = {**b, "world_id": a["world_id"]}
    assert compare(a, reused).status is Status.FAIL
    assert compare(b, a).status is Status.FAIL
    assert compare(a, {**b, "release": None}).status is Status.FAIL

    changed = {"WORKFLOW": {"status": "FAILED"}}
    c = load_record(
        run(
            tmp_path,
            Stage.FORMAL_B,
            DoubleDriver(changed),
            world="world-3",
            name="c",
        )
    )
    assert compare(a, c).status is Status.FAIL


def test_manual_intervention_and_a_dirty_runner_block_formal_acceptance(
    tmp_path: Path,
) -> None:
    record = load_record(run(tmp_path, driver=DoubleDriver()))
    patched = {
        **record,
        "manual_interventions": ["ssh edit"],
        "runner_source": {"commit": "0" * 40, "tree_clean": False},
    }
    reasons = " ".join(formal_refusals(patched, "0" * 40))
    assert "manual intervention" in reasons and "clean tree" in reasons
    checked = evaluate(patched, SCENARIO, BOUND, ROOT)
    assert next(g for g in checked if g.name == "authority").status is Status.FAIL


def test_another_scenario_version_does_not_bind(tmp_path: Path) -> None:
    record = load_record(run(tmp_path, driver=DoubleDriver()))
    other = replace(SCENARIO, document={**SCENARIO.document, "seed": 1})
    found = evaluate(record, other, BOUND, ROOT)
    assert found[0].name == "scenario_binding" and found[0].status is Status.FAIL


def test_a_checkout_other_than_the_release_blocks_formal_acceptance(
    tmp_path: Path,
) -> None:
    record = load_record(run(tmp_path, driver=DoubleDriver()))
    assert any("release commit" in r for r in formal_refusals(record, "f" * 40))


def test_an_unserialisable_observation_is_recorded_as_a_driver_error(
    tmp_path: Path,
) -> None:
    driver = DoubleDriver({"CONTEXT": {"handle": object()}})
    entries = load_record(run(tmp_path, driver=driver))["steps"]
    bad = next(e for e in entries if e["step"] == "CONTEXT")
    assert bad["status"] == "FAIL" and bad["failure_class"] == "DRIVER_ERROR:TypeError"


GENERATOR = plan("world-1")["generation"]["generator_id"]
REFUSED: list[tuple[str, dict[str, Any]]] = [
    ("invalid plan", {"PLAN_VALIDATION": {"result": "INVALID"}}),
    ("other digest", {"PLAN_VALIDATION": {"content_digest": "sha256:" + "0" * 64}}),
    ("automated", {"APPROVAL": {"automated": True}}),
    ("self", {"APPROVAL": {"approver_id": "ai-service"}}),
    ("unauthenticated", {"APPROVAL": {"authentication": {"authenticated": False}}}),
    ("other world", {"APPROVAL": {"world_id": "world-9"}}),
    ("other plan", {"APPROVAL": {"plan_version": "x"}}),
    ("extra action", {"APPROVAL": {"action_set": ["DispatchLot", "Scrap"]}}),
    ("expired", {"APPROVAL": {"expires_at": moment(-5)}}),
    ("not yet valid", {"APPROVAL": {"approved_at": moment(30)}}),
    ("incomplete", {"APPROVAL": {"expires_at": None}}),
    ("no issuer", {"APPROVAL": {"authentication": {"authenticated": True}}}),
    (
        "empty issuer",
        {"APPROVAL": {"authentication": {"authenticated": True, "issuer": ""}}},
    ),
    (
        "string flag",
        {"APPROVAL": {"authentication": {"authenticated": "yes", "issuer": "idp"}}},
    ),
    ("int automated", {"APPROVAL": {"automated": 0}}),
    ("action set text", {"APPROVAL": {"action_set": "PlaceLotOnHold,DispatchLot"}}),
    ("naive time", {"APPROVAL": {"approved_at": "2026-01-01T00:00:00"}}),
    ("offset time", {"APPROVAL": {"expires_at": "2099-01-01T00:00:00+03:00"}}),
    ("garbage time", {"APPROVAL": {"approved_at": "soon"}}),
    ("self validator", {"PLAN_VALIDATION": {"validator_identity": GENERATOR}}),
    ("no validator", {"PLAN_VALIDATION": {"validator_identity": ""}}),
    ("other state revision", {"TRIAGE_PROPOSAL": {"state_revision": "twin-rev-0"}}),
    ("other proposal", {"TRIAGE_PROPOSAL": {"proposal_id": "P-9"}}),
    ("no proposer", {"TRIAGE_PROPOSAL": {"proposer_id": None}}),
    ("other revision", {"APPROVAL": {"proposal_revision": "p-rev-0"}}),
]
GATE_FOR = {
    "invalid plan": "independent_validator",
    "other digest": "independent_validator",
    "self validator": "independent_validator",
    "no validator": "independent_validator",
}


@pytest.mark.parametrize(("name", "change"), REFUSED, ids=[i[0] for i in REFUSED])
@pytest.mark.parametrize("stage", [Stage.DRY, Stage.FORMAL_C])
def test_a_bad_validation_or_approval_never_reaches_protected_steps(
    tmp_path: Path, stage: Stage, name: str, change: dict[str, Any]
) -> None:
    driver = DoubleDriver(change)
    out = run(tmp_path, stage, driver)
    protected = {
        "WORKFLOW",
        "HOLD_COMMAND",
        "DISPATCH_COMMAND",
        "DUPLICATE_INPUT",
        "STALE_APPROVAL",
        "REPLAYED_APPROVAL",
    }
    assert not protected & set(driver.steps_seen), name
    entries = {e["step"]: e for e in load_record(out)["steps"]}
    for step in ("WORKFLOW", "DUPLICATE_INPUT"):
        assert entries[step]["status"] == "NOT_EXECUTED"
        assert entries[step]["detail"]
    # The verifier judges the same condition: the record cannot pass its gates.
    found = {
        g.name: g.status for g in evaluate(load_record(out), SCENARIO, BOUND, ROOT)
    }
    gate = GATE_FOR.get(name, "hitl")
    assert found[gate] is not Status.PASS, name


def test_a_runner_other_than_the_release_blocks_formal_acceptance(
    tmp_path: Path,
) -> None:
    record = load_record(run(tmp_path, driver=DoubleDriver()))
    other = {**record, "runner_source": {"commit": "e" * 40, "tree_clean": True}}
    assert any("runner is not" in r for r in formal_refusals(other, "0" * 40))
