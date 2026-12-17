"""Immutable scenario lineage and generated operational history (CHG-088).

This producer slice creates reproducible ScenarioInstances from explicit frozen
ScenarioVersion and SeedSet inputs. It does not define benchmark partitions,
training datasets, or model evaluation evidence.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from manufacturing_simulator.baseline import fifo
from manufacturing_simulator.errors import InvalidConfigurationError
from manufacturing_simulator.exposure import ListPublisher
from manufacturing_simulator.isolation import find_evaluator_field
from manufacturing_simulator.kernel import Kernel, TerminationReason
from manufacturing_simulator.operations.config import MAX_TICKS, FacilityConfig
from manufacturing_simulator.operations.facility import (
    KINDS,
    OperationalFacility,
    scenario_config,
)
from manufacturing_simulator.rng import validate_seed
from manufacturing_simulator.scenario import ScenarioEngine
from manufacturing_simulator.serialization import (
    event_sequence_digest,
    final_state_digest,
)

CONTRACT_VERSION = "simulator.scenario-instance.v1"
_VERSION = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
_SEED_SET_STATES = frozenset({"DRAFT", "FROZEN"})
_MAX_EVENTS = 1_000_000


class ScenarioLineageError(ValueError):
    """Stable error raised when scenario lineage is missing or inconsistent."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _canonical(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise ScenarioLineageError("CANONICAL_JSON_INVALID") from exc


def _sha256(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value).encode("ascii")).hexdigest()


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ScenarioLineageError(f"{field.upper()}_INVALID")
    return value


@dataclass(frozen=True)
class ScenarioVersionV1:
    scenario_id: str
    version: str
    generator_version: str
    definition_sha256: str
    definition: dict[str, Any]
    horizon: int
    time_unit: str = "us"
    frozen: bool = True

    def __post_init__(self) -> None:
        _text(self.scenario_id, "scenario_id")
        _text(self.generator_version, "generator_version")
        if not _VERSION.fullmatch(self.version):
            raise ScenarioLineageError("SCENARIO_VERSION_INVALID")
        if type(self.horizon) is not int or not 0 <= self.horizon <= MAX_TICKS:
            raise ScenarioLineageError("SCENARIO_HORIZON_INVALID")
        if self.time_unit != "us":
            raise ScenarioLineageError("SCENARIO_TIME_UNIT_UNSUPPORTED")
        if type(self.frozen) is not bool:
            raise ScenarioLineageError("SCENARIO_FREEZE_STATE_INVALID")
        if not isinstance(self.definition, dict):
            raise ScenarioLineageError("SCENARIO_DEFINITION_INVALID")
        # A frozen dataclass does not freeze a nested dict; retain a private JSON
        # round-trip copy and verify it again before every generation.
        object.__setattr__(self, "definition", json.loads(_canonical(self.definition)))
        if _sha256(self._digest_input()) != self.definition_sha256:
            raise ScenarioLineageError("SCENARIO_DEFINITION_DIGEST_MISMATCH")

    @classmethod
    def from_facility_config(
        cls,
        config: FacilityConfig,
        *,
        scenario_id: str,
        version: str,
        generator_version: str,
        horizon: int,
        frozen: bool = True,
    ) -> ScenarioVersionV1:
        definition = config.to_document()
        definition.pop("world_id", None)
        digest_input = {
            "definition": definition,
            "horizon": horizon,
            "time_unit": "us",
        }
        return cls(
            scenario_id=scenario_id,
            version=version,
            generator_version=generator_version,
            definition_sha256=_sha256(digest_input),
            definition=definition,
            horizon=horizon,
            frozen=frozen,
        )

    def _digest_input(self) -> dict[str, Any]:
        return {
            "definition": self.definition,
            "horizon": self.horizon,
            "time_unit": self.time_unit,
        }

    def to_document(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "version": self.version,
            "generator_version": self.generator_version,
            "definition_sha256": self.definition_sha256,
            "definition": json.loads(_canonical(self.definition)),
            "horizon": self.horizon,
            "time_unit": self.time_unit,
            "frozen": self.frozen,
        }


@dataclass(frozen=True)
class SeedSetV1:
    seed_set_id: str
    namespace: str
    purpose: str
    ordered_seeds: tuple[int, ...]
    generator_version: str
    freeze_state: str

    def __post_init__(self) -> None:
        for field_name in ("seed_set_id", "namespace", "purpose", "generator_version"):
            _text(getattr(self, field_name), field_name)
        if not isinstance(self.ordered_seeds, tuple):
            object.__setattr__(self, "ordered_seeds", tuple(self.ordered_seeds))
        if not self.ordered_seeds:
            raise ScenarioLineageError("SEED_SET_EMPTY")
        for seed in self.ordered_seeds:
            try:
                validate_seed(seed)
            except InvalidConfigurationError as exc:
                raise ScenarioLineageError("SEED_INVALID") from exc
        if len(set(self.ordered_seeds)) != len(self.ordered_seeds):
            raise ScenarioLineageError("SEED_SET_DUPLICATE_SEED")
        if self.freeze_state not in _SEED_SET_STATES:
            raise ScenarioLineageError("SEED_SET_FREEZE_STATE_INVALID")

    def to_document(self) -> dict[str, Any]:
        return {
            "seed_set_id": self.seed_set_id,
            "namespace": self.namespace,
            "purpose": self.purpose,
            "ordered_seeds": list(self.ordered_seeds),
            "generator_version": self.generator_version,
            "freeze_state": self.freeze_state,
        }


def generate_scenario_instance_v1(
    config: FacilityConfig,
    scenario_version: ScenarioVersionV1,
    seed_set: SeedSetV1,
    *,
    seed: int,
    simulation_run_id: str,
    scenario_instance_id: str,
    branch_id: str,
    generated_at: datetime,
) -> dict[str, Any]:
    """Run one exact frozen seed and return an allow-listed ScenarioInstance."""
    if not scenario_version.frozen:
        raise ScenarioLineageError("SCENARIO_VERSION_NOT_FROZEN")
    if _sha256(scenario_version._digest_input()) != scenario_version.definition_sha256:
        raise ScenarioLineageError("SCENARIO_DEFINITION_DIGEST_MISMATCH")
    if seed_set.freeze_state != "FROZEN":
        raise ScenarioLineageError("SEED_SET_NOT_FROZEN")
    if seed_set.generator_version != scenario_version.generator_version:
        raise ScenarioLineageError("GENERATOR_VERSION_MISMATCH")
    try:
        validate_seed(seed)
    except InvalidConfigurationError as exc:
        raise ScenarioLineageError("SEED_INVALID") from exc
    if seed not in seed_set.ordered_seeds:
        raise ScenarioLineageError("SEED_NOT_IN_SEED_SET")
    for value, field in (
        (simulation_run_id, "simulation_run_id"),
        (scenario_instance_id, "scenario_instance_id"),
    ):
        try:
            UUID(_text(value, field))
        except ValueError as exc:
            raise ScenarioLineageError(f"{field.upper()}_INVALID") from exc
    if branch_id != "PRIMARY":
        raise ScenarioLineageError("PRIMARY_BRANCH_REQUIRED")
    if (
        not isinstance(generated_at, datetime)
        or generated_at.tzinfo is None
        or generated_at.utcoffset() is None
    ):
        raise ScenarioLineageError("GENERATED_AT_INVALID")

    expected_version = ScenarioVersionV1.from_facility_config(
        config,
        scenario_id=scenario_version.scenario_id,
        version=scenario_version.version,
        generator_version=scenario_version.generator_version,
        horizon=scenario_version.horizon,
        frozen=scenario_version.frozen,
    )
    if expected_version.definition_sha256 != scenario_version.definition_sha256:
        raise ScenarioLineageError("SCENARIO_CONFIGURATION_MISMATCH")

    publisher = ListPublisher()
    facility = OperationalFacility(config, provider=fifo(), publisher=publisher)
    world = ScenarioEngine(KINDS).initialize(
        scenario_config(
            config,
            seed=seed,
            horizon=scenario_version.horizon,
            simulator_version=scenario_version.generator_version,
            scenario_id=scenario_version.scenario_id,
        )
    )
    kernel = Kernel(world, facility.handlers())
    result = kernel.run_to_horizon(_MAX_EVENTS)
    if result.termination not in {
        TerminationReason.QUEUE_EMPTY,
        TerminationReason.HORIZON_REACHED,
    }:
        raise ScenarioLineageError("SCENARIO_RUN_INCOMPLETE")

    records = kernel.records()
    event_digest = event_sequence_digest(records)
    state_digest = final_state_digest(world)
    history = [event.to_document() for event in publisher.events]
    document: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "scenario_instance_id": scenario_instance_id,
        "scenario_version": scenario_version.to_document(),
        "seed_set": seed_set.to_document(),
        "seed_set_sha256": _sha256(seed_set.to_document()),
        "seed": seed,
        "world_id": config.world_id,
        "simulation_run_id": simulation_run_id,
        "branch_id": branch_id,
        "simulator_version": scenario_version.generator_version,
        "configuration_sha256": config.digest(),
        "generated_at": generated_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "simulation_time": kernel.status().now,
        "processed_events": result.processed,
        "event_sequence_sha256": event_digest,
        "final_state_sha256": state_digest,
        "history_sha256": _sha256(history),
        "operational_history": history,
    }
    taint = find_evaluator_field(document)
    if taint is not None:
        raise ScenarioLineageError("EVALUATOR_FIELD_REJECTED")
    return document
