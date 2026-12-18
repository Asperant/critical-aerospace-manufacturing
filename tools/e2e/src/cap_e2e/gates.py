"""The Item 67 acceptance gates over recorded observations, and the A/B comparison.

A gate passes only on facts present in the record. Published payloads (Vision
observation, RecoveryPlan, Core command) are validated against their published
schemas; the remaining fields are the harness's own record of what a driver observed.
Passing gates on test-double records proves this checking logic, nothing more: only a
formal stage run by a real driver with a fully passing preflight can be accepted.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from cap_e2e.authorization import approval_problem, validation_problem
from cap_e2e.common import HarnessError, Status, read_json, schema_errors
from cap_e2e.records import REAL_DISPOSITION_STORES, DispositionStore
from cap_e2e.runner import REAL_DRIVERS, Stage
from cap_e2e.scenario import CheckpointSpec, Evaluator, Scenario

VISION_SCHEMA = (
    "services/vision-service/contracts/v1/inspection-observation.v1.schema.json"
)
PLAN_SCHEMA = "services/scheduler-service/contracts/v1/recovery-plan.v1.schema.json"
COMMAND_SCHEMA = (
    "services/manufacturing-core/contracts/v1/operational-command.v1.schema.json"
)
TRACED_SERVICES = {"vision", "ai", "scheduler", "automation", "core", "twin"}
TIMELINE = (
    "inspection",
    "perception",
    "proposal",
    "plan",
    "approval",
    "execution",
    "verification",
)


@dataclass(frozen=True)
class Gate:
    name: str
    status: Status
    detail: str = ""


class _Failed(Exception):
    pass


class _Missing(Exception):
    pass


class _Facts:
    def __init__(self, record: Mapping[str, Any], checkout: Path) -> None:
        self.record = record
        self.checkout = checkout
        self.steps = {entry["step"]: entry for entry in record["steps"]}

    def step(self, name: str) -> Mapping[str, Any]:
        entry = self.steps.get(name)
        if entry is None or entry["status"] != Status.PASS.value:
            raise _Missing(f"{name} was not observed")
        return cast("Mapping[str, Any]", entry["data"])

    def observed(self, *names: str) -> dict[str, Mapping[str, Any]]:
        """The data of the named steps; one that was not observed is missing."""
        return {name: self.step(name) for name in names}

    def get(self, step: str, *keys: str) -> Any:
        value: Any = self.step(step)
        for key in keys:
            if not isinstance(value, Mapping) or key not in value:
                raise _Failed(f"{step}: {'.'.join(keys)} is absent")
            value = cast("Mapping[str, Any]", value)[key]
        return value

    def payload(self, step: str, key: str, schema: str) -> Mapping[str, Any]:
        value = self.get(step, key)
        try:
            published = read_json(self.checkout / schema)
        except HarnessError:
            raise _Missing(f"published schema is unreadable: {schema}") from None
        if schema_errors(published, value):
            raise _Failed(f"{step}: payload violates its published contract")
        return cast("Mapping[str, Any]", value)


def need(condition: object, detail: str) -> None:
    if not condition:
        raise _Failed(detail)


def _plan_facts(facts: _Facts) -> tuple[Mapping[str, Any], dict[str, str]]:
    plan = facts.payload("RECOVERY_PLAN", "plan", PLAN_SCHEMA)
    need(
        plan["generation"]["kind"] == "GENERATOR_OUTPUT",
        "a development fixture is not a computed plan",
    )
    need(plan["world_id"] == facts.record["world_id"], "the plan is for another world")
    chosen = [
        item
        for item in plan["candidate_schedules"]
        if item["candidate_id"] == plan["recommended_candidate_id"]
    ]
    need(len(chosen) == 1, "exactly one candidate must be recommended")
    assigned = {a["lot_id"]: a["equipment_id"] for a in chosen[0]["assignments"]}
    return plan, assigned


def _commands(facts: _Facts, step: str, kind: str, lot: str) -> Mapping[str, Any]:
    command = facts.payload(step, "command", COMMAND_SCHEMA)
    need(command["command_type"] == kind, f"{step}: expected {kind}")
    need(command["target"]["entity_id"] == lot, f"{step}: wrong target")
    need(command["world_id"] == facts.record["world_id"], f"{step}: wrong world")
    need(facts.get(step, "accepted") is True, f"{step}: Core did not accept it")
    need(
        facts.get(step, "issued_by") == "automation"
        and facts.get(step, "workflow_run_id")
        == facts.get("WORKFLOW", "workflow_run_id"),
        f"{step}: not issued by the approved Automation workflow",
    )
    return command


def _world(facts: _Facts, scenario: Scenario, _: Evaluator) -> None:
    need(
        facts.get("INIT_WORLD", "world_id") == facts.record["world_id"],
        "the initialized world is not the run's world",
    )
    need(facts.get("INIT_WORLD", "fresh") is True, "the world must be fresh")
    need(
        facts.get("INIT_WORLD", "seed") == scenario.document["seed"],
        "the world was not seeded from the scenario",
    )
    source = scenario.document["lots"][0]
    need(
        facts.get("PROCESS_SOURCE_LOT", "lot_id") == source["lot_id"]
        and facts.get("PROCESS_SOURCE_LOT", "equipment_id")
        == source["first_equipment_id"],
        "the source lot did not run on its scenario equipment",
    )


def _vision(facts: _Facts, scenario: Scenario, expected: Evaluator) -> None:
    ref = facts.get("INSPECTION_ARTIFACT", "artifact_id")
    digest = facts.get("INSPECTION_ARTIFACT", "sha256")
    need("defect" not in facts.step("INSPECTION_ARTIFACT"), "injected defect label")
    observation = facts.payload("VISION_OBSERVATION", "observation", VISION_SCHEMA)
    source = observation["source_artifact"]
    need(
        source["artifact_id"] == ref and source["checksum"]["value"] == digest,
        "the observation was not computed from the stored artifact",
    )
    need(
        observation["subject"]["lot_id"]
        == scenario.document["inspection"]["subject_lot_id"],
        "the observation is about another lot",
    )
    need(
        observation["outcome"] == expected.document["observation_outcome"],
        "the observation does not report the abnormal condition",
    )
    anomaly = expected.document["anomaly_class"]
    if anomaly is None:
        raise _Missing("the expected anomaly class is not bound yet (Vision taxonomy)")
    classes = {str(d.get("class_label")) for d in observation["defects"]}
    need(anomaly in classes, "the expected anomaly class was not observed")


def _ai(facts: _Facts, *_: object) -> None:
    observation = facts.get("VISION_OBSERVATION", "observation")
    evidence = facts.get("TRIAGE_PROPOSAL", "evidence_refs")
    need(observation["observation_id"] in evidence, "the proposal cites no observation")
    need(facts.get("CONTEXT", "twin_revision") in evidence, "no Twin evidence cited")
    need(facts.get("TRIAGE_PROPOSAL", "authority") == "PROPOSE", "AI may only propose")
    need(facts.get("TRIAGE_PROPOSAL", "mutations") == [], "AI mutated state")


def _alternative(facts: _Facts, expected: Evaluator) -> Mapping[str, str]:
    """The allowed recovery alternative the computed plan follows."""
    assigned = _plan_facts(facts)[1]
    for option in expected.document["allowed_recovery_alternatives"]:
        if (
            assigned.get(option["dispatched_lot_id"]) == option["dispatch_equipment_id"]
            and option["excluded_equipment_id"] not in assigned.values()
        ):
            return option
    raise _Failed("the plan is not an allowed recovery alternative")


def _plan(facts: _Facts, _: Scenario, expected: Evaluator) -> None:
    _alternative(facts, expected)


def _validator(facts: _Facts, *_: object) -> None:
    _plan_facts(facts)
    observed = facts.observed("RECOVERY_PLAN", "PLAN_VALIDATION")
    reason = validation_problem(observed)
    need(reason is None, reason or "")


def _approval(facts: _Facts, *_: object) -> None:
    _plan_facts(facts)
    observed = facts.observed("RECOVERY_PLAN", "TRIAGE_PROPOSAL", "CONTEXT", "APPROVAL")
    reason = approval_problem(observed, facts.record["world_id"])
    need(reason is None, reason or "")
    granted = dt.datetime.fromisoformat(observed["APPROVAL"]["approved_at"])
    expires = dt.datetime.fromisoformat(observed["APPROVAL"]["expires_at"])
    for step in ("HOLD_COMMAND", "DISPATCH_COMMAND"):
        issued = dt.datetime.fromisoformat(facts.get(step, "issued_at"))
        need(
            granted <= issued < expires,
            f"{step}: executed outside the approval's validity",
        )


def _workflow(facts: _Facts, _: Scenario, expected: Evaluator) -> None:
    need(facts.get("WORKFLOW", "engine") == "temporal", "not a durable Temporal run")
    need(facts.get("WORKFLOW", "workflow_run_id"), "no workflow run identity")
    need(
        facts.get("WORKFLOW", "approval_id") == facts.get("APPROVAL", "approval_id"),
        "the workflow did not receive this approval",
    )
    need(
        facts.get("WORKFLOW", "freshness_checked_revision")
        == facts.get("TRIAGE_PROPOSAL", "state_revision"),
        "Automation did not recheck freshness before execution",
    )
    need(
        facts.get("WORKFLOW", "status") == expected.document["workflow_status"],
        "the workflow did not complete",
    )


def _effects(facts: _Facts, _: Scenario, expected: Evaluator) -> None:
    want = expected.document
    option = _alternative(facts, expected)
    held, moved = option["held_lot_id"], option["dispatched_lot_id"]
    _commands(facts, "HOLD_COMMAND", "PlaceLotOnHold", held)
    need(
        facts.get("HOLD_VERIFIED", "lot_id") == held
        and facts.get("HOLD_VERIFIED", "state") == "HELD",
        "the hold was accepted but not verified in state",
    )
    command = _commands(facts, "DISPATCH_COMMAND", "DispatchLot", moved)
    need(
        command["resource_id"] == option["dispatch_equipment_id"],
        "dispatched to other equipment",
    )
    need(
        facts.get("SIMULATED_EXECUTION", "lot_id") == moved
        and facts.get("SIMULATED_EXECUTION", "equipment_id")
        == option["dispatch_equipment_id"]
        and facts.get("SIMULATED_EXECUTION", "state") in want["dispatch_states"],
        "the Simulator did not execute the dispatch",
    )


def _twin(facts: _Facts, _: Scenario, expected: Evaluator) -> None:
    want = expected.document
    option = _alternative(facts, expected)
    need(
        facts.get("TWIN_PROJECTION", "source") == "event_projection",
        "the Twin is not an event projection",
    )
    need(
        facts.get("TWIN_PROJECTION", "final_revision")
        != facts.get("TWIN_PROJECTION", "initial_revision"),
        "the Twin revision did not advance",
    )
    need(
        facts.get("TWIN_PROJECTION", "lots", option["held_lot_id"], "state") == "HELD",
        "the Twin does not show the held lot",
    )
    moved = facts.get("TWIN_PROJECTION", "lots", option["dispatched_lot_id"])
    need(
        moved.get("equipment_id") == option["dispatch_equipment_id"]
        and moved.get("state") in want["dispatch_states"],
        "the Twin does not show the dispatch",
    )
    timeline = facts.get("COMMAND_CENTER", "timeline")
    need(list(timeline) == list(TIMELINE), "the incident timeline is incomplete")


def _idempotency(facts: _Facts, *_: object) -> None:
    need(facts.get("DUPLICATE_INPUT", "delivered_twice") is True, "no duplicate sent")
    need(
        facts.get("DUPLICATE_INPUT", "effects_before")
        == facts.get("DUPLICATE_INPUT", "effects_after"),
        "the duplicate caused another effect",
    )


def _replay(facts: _Facts, *_: object) -> None:
    for step in ("STALE_APPROVAL", "REPLAYED_APPROVAL"):
        need(facts.get(step, "rejected") is True, f"{step}: was not rejected")
        need(facts.get(step, "mutations") == [], f"{step}: state changed")
    approved = facts.get("APPROVAL", "proposal_revision")
    need(
        facts.get("STALE_APPROVAL", "submitted_revision") != approved,
        "the stale case used the current revision",
    )
    need(
        facts.get("REPLAYED_APPROVAL", "approval_id")
        == facts.get("APPROVAL", "approval_id"),
        "the replay did not reuse the consumed approval",
    )


def _oracle(facts: _Facts, *_: object) -> None:
    attempts = facts.get("ORACLE_NEGATIVE", "attempts")
    roles = {a.get("role") for a in attempts if a.get("denied") is True}
    need(
        roles >= {"vision", "ai", "scheduler"}
        and all(a.get("denied") is True for a in attempts),
        "a runtime credential was not denied Oracle access",
    )


def _authority(facts: _Facts, _: Scenario, expected: Evaluator) -> None:
    need(facts.record["manual_interventions"] == [], "manual intervention recorded")
    commands = {
        facts.get(step, "command", "command_id")
        for step in ("HOLD_COMMAND", "DISPATCH_COMMAND")
    }
    mutations = facts.get("MUTATION_AUDIT", "mutations")
    unauthorized = [
        m
        for m in mutations
        if m.get("actor") != "core" or m.get("command_id") not in commands
    ]
    need(
        len(unauthorized) == expected.document["unauthorized_mutations"],
        "a mutation did not go through an approved Core command",
    )
    need(
        {m.get("command_id") for m in mutations} == commands,
        "the audit does not account for both approved commands",
    )


def _tracing(facts: _Facts, *_: object) -> None:
    incident = facts.record["incident_correlation_id"]
    if not incident:
        raise _Missing("no incident was started")
    for entry in facts.record["steps"]:
        if entry["status"] == Status.PASS.value:
            need(
                entry["correlation_id"] == incident,
                f"{entry['step']}: not on the incident correlation",
            )
    need(
        set(facts.get("TRACE", "services")) >= TRACED_SERVICES,
        "the trace does not cross every service",
    )


RECORD_FIELDS = {
    "CheckpointID": "checkpoint_id",
    "ScenarioVersion": "scenario.version",
    "seed": "scenario.seed",
    "WorldID": "world_id",
    "ReleaseManifest": "release.manifest_sha256",
    "Git SHA": "release.commit",
    "EnvironmentManifest": "environment_manifest_sha256",
    "service versions": "service_versions",
    "contract versions": "contract_catalog",
    "correlation ref": "incident_correlation_id",
}
STEP_FIELDS = {
    "InspectionArtifactRef": ("INSPECTION_ARTIFACT", "artifact_id"),
    "InspectionArtifact checksum": ("INSPECTION_ARTIFACT", "sha256"),
    "VisionObservation ref": ("VISION_OBSERVATION", "observation", "observation_id"),
    "AI proposal ref": ("TRIAGE_PROPOSAL", "proposal_id"),
    "SchedulePlan ref": ("RECOVERY_PLAN", "plan", "recovery_plan_id"),
    "validation result": ("PLAN_VALIDATION", "result"),
    "ApprovalRecord ref": ("APPROVAL", "approval_id"),
    "Temporal WorkflowRunID": ("WORKFLOW", "workflow_run_id"),
    "Core CommandID (hold)": ("HOLD_COMMAND", "command", "command_id"),
    "Core CommandID (dispatch)": ("DISPATCH_COMMAND", "command", "command_id"),
    "Core effect ref (hold)": ("HOLD_COMMAND", "outcome_id"),
    "Core effect ref (dispatch)": ("DISPATCH_COMMAND", "outcome_id"),
    "final Twin revision": ("TWIN_PROJECTION", "final_revision"),
    "trace ref": ("TRACE", "services"),
}
"""The E2EEvidenceBundle minimum fields (Item 67 section 204) and where this record
holds each. The final invariant evaluation and the overall PASS/FAIL are the verifier's
own output (``evaluation-NNN.json``), so they are not in the run record. This bundle
is the E2E checkpoint's own artifact, distinct from ExperimentEvidenceBundle
(docs/02 OD-EVID-02): nothing here unifies them."""


SPEC_GATE_COVERAGE = {
    "Environment": "preflight",
    "World": "world",
    "Artifact": "vision",
    "Vision": "vision",
    "Vision contract": "vision",
    "AI": "ai_authority",
    "AI authority": "ai_authority",
    "Scheduler": "scheduler",
    "Validator": "independent_validator",
    "HITL": "hitl",
    "Workflow": "workflow",
    "Core": "core_and_execution",
    "DB boundary": "authority",
    "Simulator": "core_and_execution",
    "Twin": "twin_and_ui",
    "UI": "twin_and_ui",
    "Idempotency": "idempotency",
    "Replay safety": "replay_safety",
    "Oracle": "oracle_isolation",
    "Tracing": "tracing",
    "Reproducibility": "compare",
    "Evidence": "evidence_bundle",
}
"""Item 67's formal acceptance matrix: which harness check judges each gate."""


def _present(value: object) -> bool:
    return value is not None and value != "" and value != [] and value != {}


def _bundle(facts: _Facts, *_: object) -> None:
    """Every E2EEvidenceBundle minimum field is present in the record."""
    absent: list[str] = []
    for field, dotted in RECORD_FIELDS.items():
        value: Any = facts.record
        for key in dotted.split("."):
            value = (
                cast("Mapping[str, Any]", value).get(key)
                if isinstance(value, Mapping)
                else None
            )
        if not _present(value):
            absent.append(field)
    if absent:
        raise _Missing(f"unidentified: {', '.join(absent)}")
    for field, path in STEP_FIELDS.items():
        try:
            value = facts.get(*path)
        except _Failed:
            value = None
        if not _present(value):
            raise _Failed(f"the bundle field {field} is absent")


def _timing(facts: _Facts, *_: object) -> None:
    """Human approval time is measured separately from the technical path (s209)."""
    marks = (
        facts.get("APPROVAL", "proposal_ready_at"),
        facts.get("APPROVAL", "approval_ui_ready_at"),
        facts.get("APPROVAL", "approval_submitted_at"),
        facts.get("WORKFLOW", "resumed_at"),
    )
    instants = [dt.datetime.fromisoformat(item) for item in marks]
    need(
        all(item.utcoffset() == dt.timedelta(0) for item in instants),
        "approval timing needs UTC instants",
    )
    need(instants == sorted(instants), "approval timing marks are out of order")


Check = Callable[[_Facts, Scenario, Evaluator], None]
GATES: tuple[tuple[str, Check], ...] = (
    ("world", _world),
    ("vision", _vision),
    ("ai_authority", _ai),
    ("scheduler", _plan),
    ("independent_validator", _validator),
    ("hitl", _approval),
    ("workflow", _workflow),
    ("approval_timing", _timing),
    ("core_and_execution", _effects),
    ("twin_and_ui", _twin),
    ("idempotency", _idempotency),
    ("replay_safety", _replay),
    ("oracle_isolation", _oracle),
    ("authority", _authority),
    ("tracing", _tracing),
    ("evidence_bundle", _bundle),
)


def evaluate(
    record: Mapping[str, Any],
    scenario: Scenario,
    expected: Evaluator,
    checkout: Path,
) -> list[Gate]:
    """Every gate that applies to the record's stage. No weighting, no partial pass."""
    facts = _Facts(record, checkout)
    results = [
        Gate(
            "scenario_binding",
            Status.PASS if record["scenario"] == scenario.identity() else Status.FAIL,
        )
    ]
    for name, check in GATES:
        if name == "replay_safety" and Stage(record["stage"]) not in {
            Stage.DRY,
            Stage.FORMAL_C,
        }:
            continue
        try:
            check(facts, scenario, expected)
        except _Missing as missing:
            results.append(Gate(name, Status.NOT_EXECUTED, str(missing)))
        except _Failed as failed:
            results.append(Gate(name, Status.FAIL, str(failed)))
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            results.append(Gate(name, Status.FAIL, "malformed observation"))
        else:
            results.append(Gate(name, Status.PASS))
    return results


def verdict(gates: list[Gate]) -> Status:
    statuses = {gate.status for gate in gates}
    if Status.FAIL in statuses:
        return Status.FAIL
    return Status.PASS if statuses == {Status.PASS} else Status.NOT_EXECUTED


def formal_refusals(
    record: Mapping[str, Any],
    checkout_commit: str | None,
    store: DispositionStore | None = None,
    record_sha256: str | None = None,
    spec: CheckpointSpec | None = None,
) -> list[str]:
    """Why this record can never be accepted as formal evidence (empty = it may be)."""
    reasons: list[str] = []
    if record["stage"] == Stage.DRY.value:
        reasons.append("a dry run is feedback, not formal evidence")
    if record["driver_id"] not in REAL_DRIVERS:
        reasons.append("not produced by a registered real driver")
    if not record["preflight"] or any(
        item.get("status") != Status.PASS.value for item in record["preflight"]
    ):
        reasons.append("preflight did not pass completely")
    if record["environment_manifest_sha256"] is None:
        reasons.append("no EnvironmentManifest is identified")
    release = record["release"]
    if release is None or record["environment_id"] != "INTEGRATION":
        reasons.append("no immutable release on INTEGRATION is bound")
    elif release["commit"] != checkout_commit:
        reasons.append("verified from a checkout that is not the release commit")
    if record["scenario"]["freeze_status"] != "FROZEN":
        reasons.append("the scenario is not frozen")
    source = record["runner_source"]
    if source["tree_clean"] is not True or source["commit"] is None:
        reasons.append("the runner source is not an identified clean tree")
    elif release is not None and source["commit"] != release["commit"]:
        reasons.append("the runner is not the release commit")
    if record["manual_interventions"]:
        reasons.append("manual intervention invalidates a formal run")
    recorded = record["checkpoint_spec"]
    if recorded is None or recorded["freeze_status"] != "FROZEN":
        reasons.append("the E2ECheckpointSpec was not frozen when the run started")
    if spec is None or recorded != spec.identity():
        reasons.append("the E2ECheckpointSpec differs from the one the run used")
    reasons.extend(_disposition_refusals(record, store, record_sha256))
    if record["abandoned_calls"]:
        reasons.append(
            "a timed-out call was abandoned and may still act: its effect is "
            "unreconciled"
        )
    return reasons


def _disposition_refusals(
    record: Mapping[str, Any], store: DispositionStore | None, digest: str | None
) -> list[str]:
    """Formal acceptance needs a trusted store that says the run was not invalidated."""
    if store is None or store.store_id not in REAL_DISPOSITION_STORES or digest is None:
        return [
            "no trustworthy disposition store is bound: invalidation cannot be "
            "shown to be complete (a local sidecar can be deleted)"
        ]
    try:
        found = store.interventions(record["run_id"], digest)
    except Exception:
        found = None
    if found is None:
        return ["the disposition store could not be read for this record"]
    if found:
        return ["the disposition store records an invalidation of this run"]
    return []


def semantic_outcome(record: Mapping[str, Any]) -> dict[str, Any]:
    """The facts two runs must share. IDs, revisions and timestamps are left out."""
    facts = _Facts(record, Path("."))
    plan = facts.get("RECOVERY_PLAN", "plan")
    lots = facts.get("TWIN_PROJECTION", "lots")
    return {
        "lots": {
            name: {k: v for k, v in state.items() if k in {"state", "equipment_id"}}
            for name, state in sorted(lots.items())
        },
        "assignments": sorted(
            [a["lot_id"], a["equipment_id"]]
            for c in plan["candidate_schedules"]
            if c["candidate_id"] == plan["recommended_candidate_id"]
            for a in c["assignments"]
        ),
        "workflow": facts.get("WORKFLOW", "status"),
        "actions": sorted(facts.get("APPROVAL", "action_set")),
        "mutations": len(facts.get("MUTATION_AUDIT", "mutations")),
    }


def compare(first: Mapping[str, Any], second: Mapping[str, Any]) -> Gate:
    """RUN-A against RUN-B: same scenario and release, fresh world, same semantics."""
    if (first["stage"], second["stage"]) != ("FORMAL_A", "FORMAL_B"):
        return Gate("reproducibility", Status.FAIL, "expects RUN-A then RUN-B")
    for key in (
        "scenario",
        "release",
        "environment_id",
        "environment_manifest_sha256",
        "service_versions",
        "contract_catalog",
        "checkpoint_spec",
    ):
        if first[key] != second[key]:
            return Gate("reproducibility", Status.FAIL, f"{key} differs")
    if not first["world_id"] or first["world_id"] == second["world_id"]:
        return Gate("reproducibility", Status.FAIL, "each run needs a fresh WorldID")
    try:
        same = semantic_outcome(first) == semantic_outcome(second)
    except (_Missing, _Failed) as problem:
        return Gate("reproducibility", Status.NOT_EXECUTED, str(problem))
    except (KeyError, TypeError, AttributeError):
        return Gate("reproducibility", Status.FAIL, "malformed observation")
    return Gate(
        "reproducibility",
        Status.PASS if same else Status.FAIL,
        "" if same else "the semantic outcomes differ",
    )
