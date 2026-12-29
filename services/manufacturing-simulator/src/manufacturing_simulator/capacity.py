"""Source-level capacity run of one explicit simulated facility (WP-SIM-008).

``run_capacity`` runs the existing ``OperationalFacility`` on the existing ``Kernel``
for one caller-supplied ``FacilityConfig``, seed, horizon and finite event bound, and
returns what was observed. Nothing is chosen here: the facility, the dispatch rule,
the seed, the scenario identity, the bounds and the expected scale are all the
caller's. Randomness stays on the named seeded streams the kernel already provides.

A caller may name a WorkloadProfile record (``WorkloadProfileRef``). It is read from
the caller's profile directory and validated against the schema found there; nothing
here holds a copy of profile values, and the recorded digests show which content was
used but not that the directory is the canonical one. The configured and observed
counts are reported beside the profile's. The profile composition is approximate and
no tolerance is defined, so the comparison has no disposition. It puts facility
equipment beside ``tools`` and all lots of the run beside ``active_lots``; concurrent
active lots are not observed. The profile never changes the run.

Each NFR-CAP-002 counter is reported ``PASS`` or ``FAIL`` only when an existing
observable proves it. Otherwise it is ``NOT_MEASURED`` and says why; absence of an
observable is never read as zero:

* invalid transitions: lot lifecycle, lot execution and equipment availability
  changes pass ``states.check``, and an illegal edge fail-stops the kernel. Equipment
  health and lot hold changes are not edge-checked and are not covered, and a
  Simulator-only run does not establish the Core+Simulator+Twin NFR-CAP-002 result.
  A run that finished (queue empty or horizon reached) consumed no illegal edge; a
  fail-stop caused by one is counted. A run the event bound or another failure cut
  short leaves events unobserved, so it proves nothing and stays ``NOT_MEASURED``;
* out-of-memory: only an in-process ``MemoryError`` is observable, whether a handler
  raised it or the run path did. A cgroup kill ends the process before any result
  exists, so a result alone never proves its absence;
* corruption and cross-world leakage: no existing observable defines or detects
  either for a single world, so they stay ``NOT_MEASURED``.

The result is a raw local record. A run of a test fixture, or a run without a
measurement-context binding, is not BENCH-CAP-WORLD evidence, whatever profile it
names and however its counts compare.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from manufacturing_simulator.clock import TimeUnit
from manufacturing_simulator.errors import (
    HandlerExecutionError,
    InvalidConfigurationError,
)
from manufacturing_simulator.kernel import Kernel, TerminationReason
from manufacturing_simulator.operations import (
    KINDS,
    FacilityConfig,
    OperationalFacility,
    scenario_config,
)
from manufacturing_simulator.operations.states import IllegalTransition
from manufacturing_simulator.ports import DecisionProvider
from manufacturing_simulator.rng import validate_seed
from manufacturing_simulator.scenario import ScenarioEngine
from manufacturing_simulator.serialization import (
    event_sequence_digest,
    final_state_digest,
)
from manufacturing_simulator.validation import require_int, require_text

RESULT_SCHEMA = "simulator.capacity-run.v1"
RECORD_CLASS = "RAW_UNACCEPTED"
PROVENANCE = "SIMULATION"
PROFILE_SCHEMA = "cap.workload-profile/v1"
PROFILE_ID = re.compile(r"(WP|SP)-[A-Z0-9-]+")


class RunStatus(StrEnum):
    #: The queue emptied or the horizon was reached within the event bound.
    COMPLETED = "COMPLETED"
    #: The event bound ended the run before its horizon with work still queued.
    BOUND_REACHED = "BOUND_REACHED"
    #: A handler failed; the kernel is fail-stop and the run cannot continue.
    FAILED = "FAILED"


class Disposition(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    NOT_MEASURED = "NOT_MEASURED"


COUNTERS = (
    "corruption",
    "cross_world_leakage",
    "invalid_transitions",
    "out_of_memory",
)


@dataclass(frozen=True, slots=True)
class CounterResult:
    name: str
    disposition: Disposition
    #: The observed count; ``None`` whenever the counter is not measured.
    value: int | None
    basis: str


def provider_identity(provider: object) -> tuple[str, str]:
    """The provider's exact ``(rule_id, rule_version)``; it must be a real decider."""
    candidate: Any = provider
    try:
        rule_id, rule_version, decide = (
            candidate.rule_id,
            candidate.rule_version,
            candidate.decide,
        )
    except Exception as error:
        raise InvalidConfigurationError(
            "provider must be a DecisionProvider"
        ) from error
    if not callable(decide):
        raise InvalidConfigurationError("provider.decide must be callable")
    return (
        require_text(rule_id, "provider.rule_id"),
        require_text(rule_version, "provider.rule_version"),
    )


@dataclass(frozen=True, slots=True)
class WorkloadProfile:
    """One schema-valid operational record declaring CANONICAL, as read for a run."""

    profile_id: str
    canonical_ref: str
    tools: int
    active_lots: int
    approximate: bool
    #: Over the sorted, compact JSON, as the experiment runner hashes records.
    record_sha256: str
    schema_sha256: str


def _json_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise InvalidConfigurationError(f"{path.name} is unreadable") from error
    if not isinstance(value, dict):
        raise InvalidConfigurationError(f"{path.name} is not a JSON object")
    return value


def _digest(value: Mapping[str, Any]) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class WorkloadProfileRef:
    """Which record to bind: an exact ID in a ``records/`` + ``schemas/`` directory.

    Schema validation and digests identify the supplied files. They do not prove
    that a copied directory is the canonical registry.
    """

    profile_id: str
    profiles_dir: Path

    def load(self) -> WorkloadProfile:
        """Read and validate the record; anything unproven is rejected."""
        error = InvalidConfigurationError
        # Imported here because only the binding needs it.
        import jsonschema

        profile_id = require_text(self.profile_id, "workload_profile.profile_id")
        if not PROFILE_ID.fullmatch(profile_id):
            raise error(f"{profile_id!r} is not a workload profile ID")
        if not isinstance(self.profiles_dir, Path):
            raise error("workload_profile.profiles_dir must be a Path")
        schema = _json_object(
            self.profiles_dir / "schemas/workload-profile.v1.schema.json"
        )
        record = _json_object(self.profiles_dir / f"records/{profile_id}.json")
        if schema.get("$id") != PROFILE_SCHEMA:
            raise error(f"the schema is not {PROFILE_SCHEMA}")
        try:
            jsonschema.Draft202012Validator.check_schema(schema)
        except jsonschema.SchemaError as invalid:
            raise error("the workload profile schema is invalid") from invalid
        problems = sorted(
            problem.message
            for problem in jsonschema.Draft202012Validator(schema).iter_errors(record)
        )
        if problems:
            raise error(f"{profile_id}: {'; '.join(problems)}")
        if record["id"] != profile_id:
            raise error(f"{profile_id}: the record identifies as {record['id']}")
        if record["status"] != "CANONICAL":
            raise error(f"{profile_id}: not a canonical record")
        if record["kind"] != "OPERATIONAL":
            raise error(f"{profile_id}: not an operational profile")
        composition = record["composition"]
        return WorkloadProfile(
            profile_id=profile_id,
            canonical_ref=record["canonical_ref"],
            tools=composition["tools"],
            active_lots=composition["active_lots"],
            approximate=composition["approximate"],
            record_sha256=_digest(record),
            schema_sha256=_digest(schema),
        )


@dataclass(frozen=True, slots=True)
class CapacityRunSpec:
    """Every input of one run. Nothing is defaulted; the caller declares the scale."""

    facility: FacilityConfig
    provider: DecisionProvider
    seed: int
    scenario_id: str
    scenario_version: str
    simulator_version: str
    time_unit: TimeUnit
    horizon: int
    max_events: int
    expected_equipment: int
    expected_lots: int
    #: ``None`` is an explicit unbound run.
    workload_profile: WorkloadProfileRef | None

    def __post_init__(self) -> None:
        error = InvalidConfigurationError
        if not isinstance(self.facility, FacilityConfig):
            raise error("facility must be a FacilityConfig")
        provider_identity(self.provider)
        validate_seed(self.seed)
        for name in ("scenario_id", "scenario_version", "simulator_version"):
            require_text(getattr(self, name), name)
        if not isinstance(self.time_unit, TimeUnit):
            raise error("time_unit must be a TimeUnit")
        require_int(self.horizon, "horizon", minimum=1, error=error)
        require_int(self.max_events, "max_events", minimum=1, error=error)
        require_int(
            self.expected_equipment, "expected_equipment", minimum=1, error=error
        )
        require_int(self.expected_lots, "expected_lots", minimum=1, error=error)
        found = (len(self.facility.equipment), len(self.facility.lots))
        if found != (self.expected_equipment, self.expected_lots):
            raise error(
                f"declared scale {self.expected_equipment} equipment / "
                f"{self.expected_lots} lots does not match the facility "
                f"({found[0]} / {found[1]})"
            )
        if self.workload_profile is not None:
            if not isinstance(self.workload_profile, WorkloadProfileRef):
                raise error("workload_profile must be a WorkloadProfileRef or None")
            self.workload_profile.load()


@dataclass(frozen=True, slots=True)
class CapacityResult:
    status: RunStatus
    config_sha256: str
    world_id: str
    scenario_id: str
    scenario_version: str
    simulator_version: str
    seed: int
    provider_rule_id: str
    provider_rule_version: str
    horizon: int
    event_bound: int
    configured_equipment: int
    configured_lots: int
    observed_equipment: int
    observed_lots: int
    lots_by_lifecycle: Mapping[str, int]
    events_processed: int
    #: True when at least ``event_bound`` events were processed.
    event_bound_met: bool
    termination: str
    clock_now: int
    queue_depth: int
    #: ``sha256:``-prefixed like ``config_sha256``; ``None`` when the run failed,
    #: because a partial run has no comparable identity.
    event_sequence_sha256: str | None
    final_state_sha256: str | None
    counters: tuple[CounterResult, ...]
    failure: Mapping[str, Any] | None
    workload_profile: WorkloadProfile | None

    def counter(self, name: str) -> CounterResult:
        return next(item for item in self.counters if item.name == name)

    def _profile_record(self) -> dict[str, Any] | None:
        """The bound identity and a count comparison; deliberately no verdict."""
        profile = self.workload_profile
        if profile is None:
            return None
        return {
            "id": profile.profile_id,
            "schema_version": PROFILE_SCHEMA,
            "canonical_ref": profile.canonical_ref,
            "record_sha256": profile.record_sha256,
            "schema_sha256": profile.schema_sha256,
            "approximate": profile.approximate,
            "comparison": {
                "tools": {
                    "profile": profile.tools,
                    "configured_equipment": self.configured_equipment,
                    "observed_equipment": self.observed_equipment,
                },
                "active_lots": {
                    "profile": profile.active_lots,
                    "configured_lots": self.configured_lots,
                    "observed_lots": self.observed_lots,
                },
            },
        }

    def to_record(self) -> dict[str, Any]:
        """A JSON-ready raw record; it carries no acceptance claim."""
        return {
            "schema_version": RESULT_SCHEMA,
            "record_class": RECORD_CLASS,
            "provenance": PROVENANCE,
            "status": self.status.value,
            "workload_profile": self._profile_record(),
            "identity": {
                "config_sha256": self.config_sha256,
                "world_id": self.world_id,
                "scenario_id": self.scenario_id,
                "scenario_version": self.scenario_version,
                "simulator_version": self.simulator_version,
                "seed": self.seed,
                "provider_rule_id": self.provider_rule_id,
                "provider_rule_version": self.provider_rule_version,
            },
            "bounds": {"horizon": self.horizon, "event_bound": self.event_bound},
            "scale": {
                "configured_equipment": self.configured_equipment,
                "configured_lots": self.configured_lots,
                "observed_equipment": self.observed_equipment,
                "observed_lots": self.observed_lots,
                "lots_by_lifecycle": dict(self.lots_by_lifecycle),
            },
            "run": {
                "events_processed": self.events_processed,
                "event_bound_met": self.event_bound_met,
                "termination": self.termination,
                "clock_now": self.clock_now,
                "queue_depth": self.queue_depth,
                "event_sequence_sha256": self.event_sequence_sha256,
                "final_state_sha256": self.final_state_sha256,
                "failure": None if self.failure is None else dict(self.failure),
            },
            "counters": [
                {
                    "name": item.name,
                    "disposition": item.disposition.value,
                    "value": item.value,
                    "basis": item.basis,
                }
                for item in self.counters
            ],
        }


def _counters(
    status: RunStatus, cause: BaseException | None, processed: int
) -> tuple[CounterResult, ...]:
    illegal = isinstance(cause, IllegalTransition)
    if illegal:
        invalid = CounterResult(
            "invalid_transitions",
            Disposition.FAIL,
            1,
            "an illegal state edge fail-stopped the run",
        )
    elif status is RunStatus.FAILED:
        invalid = CounterResult(
            "invalid_transitions",
            Disposition.NOT_MEASURED,
            None,
            "the run failed for another cause and did not complete",
        )
    elif status is RunStatus.BOUND_REACHED:
        invalid = CounterResult(
            "invalid_transitions",
            Disposition.NOT_MEASURED,
            None,
            "the event bound ended the run with events still queued: the whole run "
            "was not observed, so a zero over the processed events is not a result",
        )
    else:
        invalid = CounterResult(
            "invalid_transitions",
            Disposition.PASS,
            0,
            "no illegal edge in the lot lifecycle, lot execution or equipment "
            "availability transitions that this Simulator run checks through "
            "states.check (an illegal edge fail-stops the run); none occurred in "
            f"{processed} processed events. Equipment health and lot hold changes "
            "are not edge-checked and are not covered. This does not establish the "
            "Core+Simulator+Twin NFR-CAP-002 result.",
        )
    if isinstance(cause, MemoryError):
        memory = CounterResult(
            "out_of_memory",
            Disposition.FAIL,
            1,
            "MemoryError was raised in this process, by a handler or by the run path",
        )
    else:
        memory = CounterResult(
            "out_of_memory",
            Disposition.NOT_MEASURED,
            None,
            "only an in-process MemoryError is observable; a cgroup OOM kill ends "
            "the process before any result exists",
        )
    return (
        CounterResult(
            "corruption",
            Disposition.NOT_MEASURED,
            None,
            "no existing observable defines or detects corruption; the digests "
            "identify the output and do not show its absence",
        ),
        CounterResult(
            "cross_world_leakage",
            Disposition.NOT_MEASURED,
            None,
            "one world per run: leakage between worlds has no observable here",
        ),
        invalid,
        memory,
    )


def run_capacity(spec: CapacityRunSpec) -> CapacityResult:
    """Run ``spec`` once and report. Inputs are validated before any world is built."""
    if not isinstance(spec, CapacityRunSpec):
        raise InvalidConfigurationError("spec must be a CapacityRunSpec")
    # Read again here: the identity recorded is the one this run actually used.
    rule_id, rule_version = provider_identity(spec.provider)
    profile = None if spec.workload_profile is None else spec.workload_profile.load()
    config = scenario_config(
        spec.facility,
        seed=spec.seed,
        horizon=spec.horizon,
        simulator_version=spec.simulator_version,
        scenario_id=spec.scenario_id,
        scenario_version=spec.scenario_version,
        time_unit=spec.time_unit,
    )
    facility = OperationalFacility(spec.facility, provider=spec.provider)
    kernel = Kernel(ScenarioEngine(KINDS).initialize(config), facility.handlers())

    cause: BaseException | None = None
    failure: dict[str, Any] | None = None
    termination: str
    try:
        outcome = kernel.run(spec.horizon, spec.max_events)
    except MemoryError as error:
        # Raised by the run path itself (queue, clock, recording), not by a handler,
        # so the kernel does not wrap it. An interrupt is not caught: it must stop.
        cause = error
        failure = {
            "cause": "MemoryError",
            "event_kind": None,
            "event_sequence": None,
            "event_time": None,
        }
        status = RunStatus.FAILED
        termination = "MEMORY_ERROR"
    except HandlerExecutionError as error:
        cause = error.__cause__
        failure = {
            "cause": type(cause).__name__ if cause is not None else "UNKNOWN",
            "event_kind": error.kind,
            "event_sequence": error.sequence,
            "event_time": error.time,
        }
        status = RunStatus.FAILED
        termination = "HANDLER_FAILED"
    else:
        termination = outcome.termination.value
        status = (
            RunStatus.BOUND_REACHED
            if outcome.termination is TerminationReason.EVENT_LIMIT_REACHED
            else RunStatus.COMPLETED
        )

    view = kernel.status()
    done = status is not RunStatus.FAILED
    return CapacityResult(
        status=status,
        config_sha256=spec.facility.digest(),
        world_id=spec.facility.world_id,
        scenario_id=spec.scenario_id,
        scenario_version=spec.scenario_version,
        simulator_version=spec.simulator_version,
        seed=spec.seed,
        provider_rule_id=rule_id,
        provider_rule_version=rule_version,
        horizon=spec.horizon,
        event_bound=spec.max_events,
        configured_equipment=len(spec.facility.equipment),
        configured_lots=len(spec.facility.lots),
        observed_equipment=len(facility.equipment_reports()),
        observed_lots=len(facility.lot_reports()),
        lots_by_lifecycle=dict(
            sorted(Counter(r.lifecycle for r in facility.lot_reports()).items())
        ),
        events_processed=view.processed_events,
        event_bound_met=view.processed_events >= spec.max_events,
        termination=termination,
        clock_now=view.now,
        queue_depth=view.queue_depth,
        event_sequence_sha256=(
            "sha256:" + event_sequence_digest(kernel.records()) if done else None
        ),
        final_state_sha256=(
            "sha256:" + final_state_digest(kernel.world) if done else None
        ),
        counters=_counters(status, cause, view.processed_events),
        failure=failure,
        workload_profile=profile,
    )
