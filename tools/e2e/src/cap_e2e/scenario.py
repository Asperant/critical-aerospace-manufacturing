"""E2E-SCENARIO-01: the public definition and, separately, the evaluator's expectations.

A driver only ever receives :class:`Scenario`. :class:`Evaluator` is read by the
verification step alone, so expected outcomes never enter a runtime request.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cap_e2e.common import (
    HarnessError,
    canonical,
    own_schema,
    read_json,
    schema_errors,
    sha256,
)

SCENARIOS = Path(__file__).resolve().parents[2] / "scenarios"
PUBLIC = SCENARIOS / "E2E-SCENARIO-01.v1.json"
EVALUATOR = SCENARIOS / "E2E-SCENARIO-01.v1.evaluator.json"
CHECKPOINT = SCENARIOS / "E2E-CHECKPOINT-01.v1.json"


@dataclass(frozen=True)
class Scenario:
    document: dict[str, Any]

    @property
    def digest(self) -> str:
        return sha256(canonical(self.document))

    def identity(self) -> dict[str, Any]:
        return {
            "scenario_id": self.document["scenario_id"],
            "version": self.document["version"],
            "seed": self.document["seed"],
            "sha256": self.digest,
            "freeze_status": self.document["freeze_status"],
        }


@dataclass(frozen=True)
class Evaluator:
    document: dict[str, Any]


def _checked(path: Path, schema: str) -> dict[str, Any]:
    document = read_json(path)
    errors = schema_errors(own_schema(schema), document)
    if errors:
        raise HarnessError(f"{path.name}: {'; '.join(errors)}")
    return document


def load_scenario(path: Path = PUBLIC) -> Scenario:
    document = _checked(path, "scenario.schema.json")
    equipment = {item["equipment_id"] for item in document["equipment"]}
    lots = [item["lot_id"] for item in document["lots"]]
    if len(set(lots)) != len(lots):
        raise HarnessError("lot ids must be unique")
    for lot in document["lots"]:
        named = set(lot["eligible_equipment_ids"] or ())
        if lot["first_equipment_id"] is not None:
            named.add(lot["first_equipment_id"])
        if not named <= equipment:
            raise HarnessError("a lot names unknown equipment")
    if document["inspection"]["subject_lot_id"] not in lots:
        raise HarnessError("the inspection subject is not a scenario lot")
    return Scenario(document)


def load_evaluator(scenario: Scenario, path: Path = EVALUATOR) -> Evaluator:
    document = _checked(path, "evaluator.schema.json")
    if (document["scenario_id"], document["version"]) != (
        scenario.document["scenario_id"],
        scenario.document["version"],
    ):
        raise HarnessError("evaluator expectations belong to another scenario version")
    return Evaluator(document)


@dataclass(frozen=True)
class CheckpointSpec:
    """The E2ECheckpointSpec (Item 67 sections 205-206): versioned before formal runs.

    Public like the scenario: it names expected outcomes only by reference to the
    evaluator file.
    """

    document: dict[str, Any]

    @property
    def digest(self) -> str:
        return sha256(canonical(self.document))

    def identity(self) -> dict[str, Any]:
        return {
            "checkpoint_id": self.document["checkpoint_id"],
            "version": self.document["version"],
            "sha256": self.digest,
            "freeze_status": self.document["freeze_status"],
        }


def load_checkpoint(scenario: Scenario, path: Path = CHECKPOINT) -> CheckpointSpec:
    document = _checked(path, "checkpoint.schema.json")
    named = (document["scenario"]["scenario_id"], document["scenario"]["version"])
    if named != (scenario.document["scenario_id"], scenario.document["version"]):
        raise HarnessError("the checkpoint spec names another scenario version")
    return CheckpointSpec(document)
