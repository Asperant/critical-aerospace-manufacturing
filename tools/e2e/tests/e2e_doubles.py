"""A TEST-DOUBLE driver built from published contract fixtures.

It exists to exercise the harness's own checking logic. Nothing it produces is an
observation of a real service, and its records are refused as formal evidence.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
from pathlib import Path
from typing import Any

from cap_e2e.runner import Observation, StepContext

ROOT = Path(__file__).resolve().parents[3]


def fixture(path: str) -> dict[str, Any]:
    return json.loads((ROOT / path).read_text("utf-8"))


ARTIFACT_ID = "3f2b6c1e-8d4a-4e7b-9a21-5c0d7e9f1a42"
ARTIFACT_SHA = "a" * 64
HOLD_ID = "11111111-1111-4111-8111-111111111111"
DISPATCH_ID = "33333333-3333-4333-8333-333333333333"
ANOMALY = "test_anomaly"
NOW = dt.datetime.now(dt.UTC)


def moment(minutes: int) -> str:
    return (NOW + dt.timedelta(minutes=minutes)).isoformat(timespec="seconds")


ISSUED = {
    "issued_by": "automation",
    "workflow_run_id": "wf-1",
    "issued_at": moment(0),
}


def observation() -> dict[str, Any]:
    value = fixture(
        "services/vision-service/contracts/v1/"
        "inspection-observation.defect-candidates.json"
    )
    value["subject"]["lot_id"] = "LOT-A"
    value["source_artifact"]["artifact_id"] = ARTIFACT_ID
    value["source_artifact"]["checksum"]["value"] = ARTIFACT_SHA
    value["defects"][0]["class_label"] = ANOMALY
    return value


def plan(world: str) -> dict[str, Any]:
    value = fixture("services/scheduler-service/contracts/v1/recovery-plan.v1.json")
    value["world_id"] = world
    value["generation"]["kind"] = "GENERATOR_OUTPUT"
    candidate = value["candidate_schedules"][0]
    candidate["assignments"] = [candidate["assignments"][0]]
    candidate["assignments"][0].update(lot_id="LOT-B", equipment_id="CNC-5AX-02")
    value["recommended_candidate_id"] = candidate["candidate_id"]
    return value


def command(name: str, world: str, lot: str, command_id: str) -> dict[str, Any]:
    value = fixture(
        f"services/manufacturing-core/contracts/v1/operational-command.{name}.json"
    )
    value.update(world_id=world, command_id=command_id)
    value["target"]["entity_id"] = lot
    if name == "dispatch":
        value["resource_id"] = "CNC-5AX-02"
    return value


def steps(context: StepContext) -> dict[str, dict[str, Any]]:
    world = context.world_id
    made = plan(world)
    return {
        "INIT_WORLD": {"world_id": world, "fresh": True, "seed": 20261203},
        "PROCESS_SOURCE_LOT": {"lot_id": "LOT-A", "equipment_id": "CNC-5AX-01"},
        "INSPECTION_ARTIFACT": {"artifact_id": ARTIFACT_ID, "sha256": ARTIFACT_SHA},
        "VISION_OBSERVATION": {"observation": observation()},
        "CONTEXT": {"twin_revision": "twin-rev-1"},
        "TRIAGE_PROPOSAL": {
            "proposal_id": "P-1",
            "proposal_revision": "p-rev-2",
            "proposer_id": "ai-service",
            "state_revision": "twin-rev-1",
            "authority": "PROPOSE",
            "evidence_refs": [observation()["observation_id"], "twin-rev-1"],
            "mutations": [],
        },
        "RECOVERY_PLAN": {"plan": made},
        "PLAN_VALIDATION": {
            "result": "VALID",
            "validator_identity": "independent-validator",
            "content_digest": made["content_digest"],
        },
        "APPROVAL": {
            "approval_id": "AP-1",
            "approver_id": "operator-1",
            "world_id": world,
            "authentication": {"authenticated": True, "issuer": "idp"},
            "automated": False,
            "proposal_id": "P-1",
            "proposal_revision": "p-rev-2",
            "plan_id": made["recovery_plan_id"],
            "plan_version": made["content_digest"],
            "action_set": ["PlaceLotOnHold", "DispatchLot"],
            "approved_at": moment(-1),
            "expires_at": moment(60),
            "proposal_ready_at": moment(-5),
            "approval_ui_ready_at": moment(-4),
            "approval_submitted_at": moment(-1),
        },
        "WORKFLOW": {
            "engine": "temporal",
            "workflow_run_id": "wf-1",
            "approval_id": "AP-1",
            "freshness_checked_revision": "twin-rev-1",
            "resumed_at": moment(0),
            "status": "COMPLETED",
        },
        "HOLD_COMMAND": {
            "command": command("place-hold", world, "LOT-A", HOLD_ID),
            "accepted": True,
            "outcome_id": "55555555-5555-4555-8555-555555555551",
            **ISSUED,
        },
        "HOLD_VERIFIED": {"lot_id": "LOT-A", "state": "HELD"},
        "DISPATCH_COMMAND": {
            "command": command("dispatch", world, "LOT-B", DISPATCH_ID),
            "accepted": True,
            "outcome_id": "55555555-5555-4555-8555-555555555552",
            **ISSUED,
        },
        "SIMULATED_EXECUTION": {
            "lot_id": "LOT-B",
            "equipment_id": "CNC-5AX-02",
            "state": "PROCESSING",
        },
        "TWIN_PROJECTION": {
            "source": "event_projection",
            "initial_revision": 1,
            "final_revision": 5,
            "lots": {
                "LOT-A": {"state": "HELD"},
                "LOT-B": {"state": "PROCESSING", "equipment_id": "CNC-5AX-02"},
            },
        },
        "COMMAND_CENTER": {
            "timeline": [
                "inspection",
                "perception",
                "proposal",
                "plan",
                "approval",
                "execution",
                "verification",
            ]
        },
        "DUPLICATE_INPUT": {
            "delivered_twice": True,
            "effects_before": 2,
            "effects_after": 2,
        },
        "STALE_APPROVAL": {
            "submitted_revision": "p-rev-1",
            "rejected": True,
            "mutations": [],
        },
        "REPLAYED_APPROVAL": {
            "approval_id": "AP-1",
            "rejected": True,
            "mutations": [],
        },
        "ORACLE_NEGATIVE": {
            "attempts": [
                {"role": role, "denied": True} for role in ("vision", "ai", "scheduler")
            ]
        },
        "MUTATION_AUDIT": {
            "mutations": [
                {"actor": "core", "command_id": HOLD_ID},
                {"actor": "core", "command_id": DISPATCH_ID},
            ]
        },
        "TRACE": {
            "services": ["vision", "ai", "scheduler", "automation", "core", "twin"]
        },
    }


class DoubleDriver:
    """Replays the table above; ``change`` edits one step, ``fail`` raises at one."""

    driver_id = "test-double"
    side_effects = False

    def __init__(
        self,
        change: dict[str, Any] | None = None,
        fail: dict[str, Exception] | None = None,
    ) -> None:
        self.change = change or {}
        self.fail = fail or {}
        self.seen: list[StepContext] = []
        self.steps_seen: list[str] = []

    def perform(self, step: str, context: StepContext) -> Observation:
        self.seen.append(context)
        self.steps_seen.append(step)
        if step in self.fail:
            raise self.fail[step]
        data = copy.deepcopy(steps(context)[step])
        data.update(self.change.get(step, {}))
        return Observation(data, context.incident_correlation_id)
