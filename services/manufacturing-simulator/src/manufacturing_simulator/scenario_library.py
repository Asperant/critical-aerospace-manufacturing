"""Versioned controlled-simulation scenarios and operational-history export.

This is a synthetic data producer. It exports only the Simulator's positively
allow-listed operational events and their scenario/seed provenance; it has no
Oracle or evaluator input.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TypedDict, cast

from manufacturing_simulator.baseline import fifo
from manufacturing_simulator.clock import TimeUnit
from manufacturing_simulator.errors import InvalidSeedError
from manufacturing_simulator.exposure import ListPublisher
from manufacturing_simulator.kernel import Kernel, TerminationReason
from manufacturing_simulator.operations import (
    KINDS,
    EquipmentSpec,
    FacilityConfig,
    FailureSpec,
    HoldSpec,
    LotSpec,
    MaintenanceSpec,
    OperationalFacility,
    ReworkDirectiveSpec,
    RouteSpec,
    VisitSpec,
    scenario_config,
)
from manufacturing_simulator.rng import validate_seed
from manufacturing_simulator.scenario import ScenarioEngine
from manufacturing_simulator.serialization import (
    canonical_bytes,
    event_sequence_digest,
    final_state_digest,
)


class ScenarioLibraryError(ValueError):
    """A scenario or seed set is invalid or not registered."""


class RunExport(TypedDict):
    seed: int
    event_count: int
    event_history_sha256: str
    event_sequence_digest: str
    final_state_digest: str


class ExportedEvent(TypedDict):
    kind: str
    time: int
    world_id: str
    correlation_id: str
    provenance: str
    attributes: dict[str, str]


class HistoryRecord(TypedDict):
    provenance_class: str
    scenario_id: str
    scenario_version: str
    scenario_family: str
    scenario_config_sha256: str
    seed_set_id: str
    seed_set_version: str
    seed: int
    simulator_version: str
    simulation_time_unit: str
    event: ExportedEvent


class OperationalHistoryBundle(TypedDict):
    schema_version: str
    provenance_class: str
    oracle_data_included: bool
    scenario: dict[str, str]
    seed_set: dict[str, str | list[int]]
    event_history_sha256: str
    runs: list[RunExport]
    records: list[HistoryRecord]


class V2SimulationTime(TypedDict):
    start_tick: int
    horizon_tick: int
    unit: str


class V2RecordSimulationTime(TypedDict):
    tick: int
    unit: str


class V2CanonicalReferences(TypedDict):
    binding_status: str
    core_revision: str | None
    product_family: str | None
    lot: str | None
    route: str | None
    operation: str | None
    resource: str | None
    serialized_component: str | None


class V2Run(TypedDict):
    scenario_id: str
    scenario_version: str
    seed_set_id: str
    seed_set_version: str
    seed: int
    world_id: str
    simulator_version: str
    scenario_revision_sha256: str
    simulation_run_id: str
    simulation_time: V2SimulationTime
    event_count: int
    event_history_sha256: str
    event_sequence_digest: str
    final_state_digest: str
    canonical_binding_status: str


class V2HistoryRecord(HistoryRecord):
    world_id: str
    simulation_run_id: str
    scenario_revision_sha256: str
    event_index: int
    simulation_time: V2RecordSimulationTime
    canonical_references: V2CanonicalReferences


class OperationalHistoryBundleV2(TypedDict):
    schema_version: str
    provenance_class: str
    oracle_data_included: bool
    scenario: dict[str, str]
    seed_set: dict[str, str | list[int]]
    event_history_sha256: str
    canonical_binding_status: str
    runs: list[V2Run]
    records: list[V2HistoryRecord]


@dataclass(frozen=True, slots=True)
class SeedSet:
    seed_set_id: str
    version: str
    seeds: tuple[int, ...]

    def __post_init__(self) -> None:
        if not self.seed_set_id.strip() or not self.version.strip():
            raise ScenarioLibraryError("SeedSet identity and version are required")
        if not self.seeds or any(
            type(seed) is not int or seed < 0 for seed in self.seeds
        ):
            raise ScenarioLibraryError("SeedSet requires non-negative integer seeds")
        if len(set(self.seeds)) != len(self.seeds):
            raise ScenarioLibraryError("SeedSet seeds must be unique")
        try:
            for seed in self.seeds:
                validate_seed(seed)
        except InvalidSeedError as exc:
            raise ScenarioLibraryError(
                "SeedSet seed is outside the supported range"
            ) from exc


@dataclass(frozen=True, slots=True)
class ScenarioVersion:
    scenario_id: str
    version: str
    family: str
    simulator_version: str
    time_unit: TimeUnit
    horizon: int
    facility: FacilityConfig
    component_bindings: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def __post_init__(self) -> None:
        for name in ("scenario_id", "version", "family", "simulator_version"):
            if not getattr(self, name).strip():
                raise ScenarioLibraryError(f"{name} is required")
        if not isinstance(self.time_unit, TimeUnit):
            raise ScenarioLibraryError("time_unit must be a supported TimeUnit")
        if type(self.horizon) is not int or self.horizon <= 0:
            raise ScenarioLibraryError("horizon must be a positive integer")
        if self.facility.world_id == "PRIMARY":
            raise ScenarioLibraryError("synthetic scenarios cannot use PRIMARY world")

    @property
    def config_sha256(self) -> str:
        facility_digest = self.facility.digest()
        if not self.component_bindings:
            return facility_digest
        return hashlib.sha256(
            canonical_bytes(
                {
                    "facility_sha256": facility_digest,
                    "component_bindings": [
                        {"lot_id": lot_id, "component_ids": list(component_ids)}
                        for lot_id, component_ids in self.component_bindings
                    ],
                }
            )
        ).hexdigest()


class ScenarioRegistry:
    """Immutable-by-identity registry; publishing a new version adds a new key."""

    def __init__(self, scenarios: tuple[ScenarioVersion, ...]) -> None:
        by_key: dict[tuple[str, str], ScenarioVersion] = {}
        for scenario in scenarios:
            key = (scenario.scenario_id, scenario.version)
            if key in by_key:
                raise ScenarioLibraryError("duplicate ScenarioVersion identity")
            by_key[key] = scenario
        self._scenarios: Mapping[tuple[str, str], ScenarioVersion] = by_key

    def get(self, scenario_id: str, version: str) -> ScenarioVersion:
        try:
            return self._scenarios[(scenario_id, version)]
        except KeyError:
            raise ScenarioLibraryError("unknown ScenarioVersion") from None

    def versions(self) -> tuple[ScenarioVersion, ...]:
        return tuple(self._scenarios[key] for key in sorted(self._scenarios))


class SeedSetRegistry:
    """Versioned, immutable seed groups selected by exact identity."""

    def __init__(self, seed_sets: tuple[SeedSet, ...]) -> None:
        by_key: dict[tuple[str, str], SeedSet] = {}
        for seed_set in seed_sets:
            key = (seed_set.seed_set_id, seed_set.version)
            if key in by_key:
                raise ScenarioLibraryError("duplicate SeedSet identity")
            by_key[key] = seed_set
        self._seed_sets: Mapping[tuple[str, str], SeedSet] = by_key

    def get(self, seed_set_id: str, version: str) -> SeedSet:
        try:
            return self._seed_sets[(seed_set_id, version)]
        except KeyError:
            raise ScenarioLibraryError("unknown SeedSet") from None

    def versions(self) -> tuple[SeedSet, ...]:
        return tuple(self._seed_sets[key] for key in sorted(self._seed_sets))


def _facility(family: str) -> FacilityConfig:
    inspection_defect = 1000 if family == "excursion" else 75
    route = RouteSpec(
        "ROUTE-A",
        "route-a-r1",
        (
            VisitSpec("MILL-1", "MILL", ("MILL-A", "MILL-B"), 12),
            VisitSpec(
                "INSPECT-1", "INSPECT", ("INSPECT-A",), 8, True, inspection_defect
            ),
            VisitSpec("MILL-2", "MILL", ("MILL-A", "MILL-B"), 10),
        ),
    )
    lots = tuple(
        LotSpec(f"SYN-LOT-{n:02d}", f"SYN-ORDER-{n:02d}", "ROUTE-A", due_at=500)
        for n in range(1, 9)
    )
    failures = (
        (FailureSpec("MILL-A", 18),)
        if family in {"failure", "bottleneck"}
        else (FailureSpec("INSPECT-A", 1),)
        if family == "rework"
        else ()
    )
    maintenance = (MaintenanceSpec("MILL-B", 0, 14),) if family == "maintenance" else ()
    holds = (HoldSpec("SYN-LOT-01", 7, 24),) if family in {"hold", "excursion"} else ()
    reworks = (
        (
            ReworkDirectiveSpec(
                "SYN-DIRECTIVE-01", "SYN-LOT-02", 100, "MILL-1", "INSPECT-1", "REWORK-A"
            ),
        )
        if family == "rework"
        else ()
    )
    rework_routes = (
        (
            RouteSpec(
                "REWORK-A",
                "rework-a-r1",
                (VisitSpec("REWORK-1", "MILL", ("MILL-A", "MILL-B"), 9),),
            ),
        )
        if reworks
        else ()
    )
    return FacilityConfig(
        world_id=f"SYNTHETIC-{family.upper()}-WORLD",
        equipment=(
            EquipmentSpec("MILL-A", ("MILL",), mtbf=80, mttr=9),
            EquipmentSpec("MILL-B", ("MILL",), mtbf=95, mttr=11),
            EquipmentSpec(
                "INSPECT-A",
                ("INSPECT",),
                mttr=300 if family == "rework" else 10,
            ),
        ),
        routes=(route,),
        lots=lots,
        failures=failures,
        maintenance=maintenance,
        holds=holds,
        reworks=reworks,
        rework_routes=rework_routes,
    )


SCENARIO_REGISTRY = ScenarioRegistry(
    tuple(
        ScenarioVersion(
            scenario_id=f"synthetic-{family}",
            version="1.0.0",
            family=family,
            simulator_version="opsem-1",
            time_unit=TimeUnit.MICROSECOND,
            horizon=600,
            facility=_facility(family),
        )
        for family in (
            "nominal",
            "bottleneck",
            "failure",
            "maintenance",
            "hold",
            "excursion",
            "rework",
        )
    )
)

SEED_SET_REGISTRY = SeedSetRegistry(
    (SeedSet("operational-development", "1.0.0", (7, 19, 43, 101)),)
)


def export_operational_history(
    scenario: ScenarioVersion, seed_set: SeedSet, *, max_events: int = 100_000
) -> OperationalHistoryBundle:
    """Run and export event history with reproducible identities and SHA-256 lineage."""
    if type(max_events) is not int or max_events <= 0:
        raise ScenarioLibraryError("max_events must be positive")
    records: list[HistoryRecord] = []
    runs: list[RunExport] = []
    for seed in seed_set.seeds:
        config = scenario_config(
            scenario.facility,
            seed=seed,
            horizon=scenario.horizon,
            simulator_version=scenario.simulator_version,
            scenario_id=scenario.scenario_id,
            scenario_version=scenario.version,
            time_unit=scenario.time_unit,
        )
        publisher = ListPublisher()
        facility = OperationalFacility(
            scenario.facility, provider=fifo(), publisher=publisher
        )
        world = ScenarioEngine(KINDS).initialize(config)
        kernel = Kernel(world, facility.handlers())
        result = kernel.run_to_horizon(max_events)
        if result.termination not in {
            TerminationReason.QUEUE_EMPTY,
            TerminationReason.HORIZON_REACHED,
        }:
            raise ScenarioLibraryError("incomplete simulation cannot be exported")
        start = len(records)
        for event in publisher.events:
            records.append(
                {
                    "provenance_class": "SYNTHETIC",
                    "scenario_id": scenario.scenario_id,
                    "scenario_version": scenario.version,
                    "scenario_family": scenario.family,
                    "scenario_config_sha256": scenario.config_sha256,
                    "seed_set_id": seed_set.seed_set_id,
                    "seed_set_version": seed_set.version,
                    "seed": seed,
                    "simulator_version": scenario.simulator_version,
                    "simulation_time_unit": scenario.time_unit.value,
                    "event": cast(ExportedEvent, event.to_document()),
                }
            )
        run_records = records[start:]
        run_bytes = b"".join(canonical_bytes(item) + b"\n" for item in run_records)
        runs.append(
            {
                "seed": seed,
                "event_count": len(run_records),
                "event_history_sha256": hashlib.sha256(run_bytes).hexdigest(),
                "event_sequence_digest": event_sequence_digest(kernel.records()),
                "final_state_digest": final_state_digest(world),
            }
        )
    data_bytes = b"".join(canonical_bytes(item) + b"\n" for item in records)
    return {
        "schema_version": "simulator.operational-history-export.v1",
        "provenance_class": "SYNTHETIC",
        "oracle_data_included": False,
        "scenario": {
            "scenario_id": scenario.scenario_id,
            "scenario_version": scenario.version,
            "scenario_family": scenario.family,
            "simulator_version": scenario.simulator_version,
            "simulation_time_unit": scenario.time_unit.value,
            "config_sha256": scenario.config_sha256,
        },
        "seed_set": {
            "seed_set_id": seed_set.seed_set_id,
            "seed_set_version": seed_set.version,
            "seeds": list(seed_set.seeds),
        },
        "event_history_sha256": hashlib.sha256(data_bytes).hexdigest(),
        "runs": runs,
        "records": records,
    }


def export_operational_history_v2(
    scenario: ScenarioVersion, seed_set: SeedSet, *, max_events: int = 100_000
) -> OperationalHistoryBundleV2:
    """Export additive run-level identity and explicit canonical-reference status.

    The v2 run identity is deterministic for an exact scenario/configuration/seed
    tuple. Replaying that tuple therefore preserves the identity and makes replay
    comparison possible. Core references remain UNBOUND until a caller supplies
    an authoritative Core binding; Simulator identifiers are never promoted to
    Core identifiers here.
    """
    source = export_operational_history(scenario, seed_set, max_events=max_events)
    source_runs = {int(run["seed"]): run for run in source["runs"]}
    runs: list[V2Run] = []
    records: list[V2HistoryRecord] = []
    for seed in seed_set.seeds:
        run = source_runs[seed]
        identity: dict[str, str | int] = {
            "scenario_id": scenario.scenario_id,
            "scenario_version": scenario.version,
            "seed_set_id": seed_set.seed_set_id,
            "seed_set_version": seed_set.version,
            "seed": seed,
            "world_id": scenario.facility.world_id,
            "simulator_version": scenario.simulator_version,
            "scenario_revision_sha256": scenario.config_sha256,
        }
        simulation_run_id = (
            "simrun-sha256:" + hashlib.sha256(canonical_bytes(identity)).hexdigest()
        )
        run_records: list[V2HistoryRecord] = []
        for event_index, source_record in enumerate(
            record for record in source["records"] if int(record["seed"]) == seed
        ):
            event = source_record["event"]
            run_records.append(
                {
                    **source_record,
                    "world_id": scenario.facility.world_id,
                    "simulation_run_id": simulation_run_id,
                    "scenario_revision_sha256": scenario.config_sha256,
                    "event_index": event_index,
                    "simulation_time": {
                        "tick": int(event["time"]),
                        "unit": scenario.time_unit.value,
                    },
                    "canonical_references": {
                        "binding_status": "UNBOUND",
                        "core_revision": None,
                        "product_family": None,
                        "lot": None,
                        "route": None,
                        "operation": None,
                        "resource": None,
                        "serialized_component": None,
                    },
                }  # type: ignore[typeddict-item]
            )
        run_history = b"".join(
            canonical_bytes(record) + b"\n" for record in run_records
        )
        records.extend(run_records)
        runs.append(
            {
                **identity,
                "simulation_run_id": simulation_run_id,
                "simulation_time": {
                    "start_tick": 0,
                    "horizon_tick": scenario.horizon,
                    "unit": scenario.time_unit.value,
                },
                "event_count": len(run_records),
                "event_history_sha256": hashlib.sha256(run_history).hexdigest(),
                "event_sequence_digest": run["event_sequence_digest"],
                "final_state_digest": run["final_state_digest"],
                "canonical_binding_status": "UNBOUND",
            }  # type: ignore[typeddict-item]
        )
    event_bytes = b"".join(canonical_bytes(record) + b"\n" for record in records)
    return {
        "schema_version": "simulator.operational-history-export.v2",
        "provenance_class": "SYNTHETIC",
        "oracle_data_included": False,
        "scenario": source["scenario"],
        "seed_set": source["seed_set"],
        "event_history_sha256": hashlib.sha256(event_bytes).hexdigest(),
        "canonical_binding_status": "UNBOUND",
        "runs": runs,
        "records": records,
    }


def export_jsonl(
    bundle: OperationalHistoryBundle | OperationalHistoryBundleV2,
) -> bytes:
    return b"".join(canonical_bytes(record) + b"\n" for record in bundle["records"])
