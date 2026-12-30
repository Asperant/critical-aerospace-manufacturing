"""TEST DOUBLES: development fixtures for the revalidation guard.

Nothing here is a producer, an adapter or evidence of a real boundary. The Core
command content comes from the published fixtures and is checked with the real
published schema; every other fact is invented for a unit test.
"""

from __future__ import annotations

import copy
import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from automation import (
    ActionBinding,
    ApprovalFact,
    CoreEffectFact,
    GuardedSubmitter,
    PolicyFact,
    Ports,
    StateFact,
    SubmitOutcome,
    SubmitStatus,
    ValidationFact,
)
from automation.command import CoreCommandSchema, command_digest
from automation.model import StateRevision

ROOT = Path(__file__).resolve().parents[3]
CONTRACTS = ROOT / "services" / "manufacturing-core" / "contracts" / "v1"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
PLAN_DIGEST = "sha256:" + "a" * 64
SCHEMA = CoreCommandSchema.from_repo(ROOT)


def fixture(name: str = "dispatch") -> dict[str, Any]:
    path = CONTRACTS / f"operational-command.{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def moment(minutes: int) -> datetime:
    return NOW + timedelta(minutes=minutes)


class Providers:
    """Fact providers; a fact may be None (absent) or an Exception (it raises)."""

    def __init__(self, **facts: Any) -> None:
        self.facts = facts
        self.calls: Counter[str] = Counter()
        self.on_call: Callable[[str], None] | None = None

    def _get(self, name: str) -> Any:
        self.calls[name] += 1
        if self.on_call is not None:
            self.on_call(name)
        value = self.facts[name]
        if isinstance(value, Exception):
            raise value
        return value

    def read_state(self, world_id: str, environment_id: str, entities: Any) -> Any:
        return self._get("state")

    def evaluate(self, binding: ActionBinding) -> Any:
        return self._get("policy")

    def find(self, binding: ActionBinding) -> Any:
        return self._get("approval")

    def report(self, binding: ActionBinding) -> Any:
        return self._get("validation")


class CountingSubmitter:
    def __init__(self, outcome: Any = None) -> None:
        self.outcome = outcome or SubmitOutcome(SubmitStatus.ACCEPTED, "out-1")
        self.sent: list[dict[str, Any]] = []
        self.before_return: Any = None

    def submit(self, command: Any) -> Any:
        self.sent.append(command)
        if self.before_return:
            self.before_return()
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def binding_for(
    command: dict[str, Any], action_id: str = "act-1", **changes: Any
) -> ActionBinding:
    target = command["target"]
    revision = command["expected"].get("expected_revision", "lot-r3")
    basis = [
        {"entity_type": target["entity_type"], "entity_id": target["entity_id"]}
        | {"revision": revision},
        {"entity_type": "Resource", "entity_id": "CNC-001", "revision": "res-r7"},
    ]
    payload: dict[str, Any] = {
        "action_id": action_id,
        "world_id": command["world_id"],
        "environment_id": "env-int-1",
        "proposal_id": "prop-1",
        "proposal_revision": "rev-2",
        "plan_id": "plan-1",
        "plan_digest": PLAN_DIGEST,
        "plan_producer_id": "scheduler-1",
        "command_type": command["command_type"],
        "command_version": command["command_version"],
        "target_type": target["entity_type"],
        "target_id": target["entity_id"],
        "command_digest": command_digest(command),
        "state_basis": basis,
    }
    return ActionBinding.parse(payload | changes)


def facts_for(binding: ActionBinding) -> dict[str, Any]:
    return {
        "state": StateFact(
            binding.world_id, binding.environment_id, "PRIMARY", binding.state_basis
        ),
        "policy": PolicyFact("ALLOW", "policy-r4", True),
        "approval": ApprovalFact(
            "appr-1",
            "human-1",
            "ai-triage",
            True,
            False,
            False,
            binding.world_id,
            binding.proposal_id,
            binding.proposal_revision,
            binding.plan_id,
            binding.plan_digest,
            (binding.action_id,),
            moment(-10),
            moment(50),
        ),
        "validation": ValidationFact(
            "val-1",
            "INDEPENDENT_VALIDATOR",
            "validator-1",
            binding.plan_producer_id,
            "VALID",
            binding.world_id,
            binding.plan_id,
            binding.plan_digest,
            binding.state_basis,
        ),
    }


class NoPriorEffect:
    """Core's event lookup answering that the command has no effect yet."""

    def find(self, request: Any) -> CoreEffectFact:
        return CoreEffectFact("NOT_FOUND")


@dataclass
class Case:
    command: dict[str, Any]
    binding: ActionBinding
    providers: Providers
    submitter: CountingSubmitter = field(default_factory=CountingSubmitter)
    now: datetime = NOW

    def ports(self) -> Ports:
        return Ports(
            SCHEMA, self.providers, self.providers, self.providers, self.providers
        )

    def guard(self) -> GuardedSubmitter:
        return GuardedSubmitter(self.submitter, self.ports(), effects=NoPriorEffect())

    def change(self, name: str, **changes: Any) -> None:
        self.providers.facts[name] = replace(self.providers.facts[name], **changes)

    def revision(self, entity_id: str, revision: str) -> None:
        state: StateFact = self.providers.facts["state"]
        updated = tuple(
            replace(r, revision=revision) if r.entity_id == entity_id else r
            for r in state.revisions
        )
        self.providers.facts["state"] = replace(state, revisions=updated)

    def moved_on(self) -> None:
        """The target's canonical revision changed after the command was built."""
        self.revision(self.command["target"]["entity_id"], "moved-on")


def build(name: str = "dispatch", **command_changes: Any) -> Case:
    command = copy.deepcopy(fixture(name)) | command_changes
    binding = binding_for(command)
    return Case(command, binding, Providers(**facts_for(binding)))


def basis(target_revision: str) -> tuple[StateRevision, ...]:
    return (StateRevision("Lot", "LOT-001", target_revision),)
