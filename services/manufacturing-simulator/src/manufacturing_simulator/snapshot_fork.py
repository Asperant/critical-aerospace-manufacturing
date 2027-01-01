"""Versioned world snapshot, deterministic restore, fork, and isolation guards (WP-SIM-004).

Captures the full deterministic discrete-event kernel, operational facility state,
PCG64 RNG stream states, and future event queue into a digest-verified
``simulator.world-snapshot.v1`` document. Forks derive an isolated child world under
a distinct ``WorldID`` with optional Common Random Numbers (CRN) or seed override,
and strict world-scope checks prevent any cross-world mutation or Oracle leakage.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

from cap_artifacts import (
    ArtifactReference,
    ArtifactStore,
    IntegrityError,
    InvalidReferenceError,
    StoreError,
)

from manufacturing_simulator.clock import TimeUnit
from manufacturing_simulator.errors import (
    CanonicalizationError,
    WorldScopeMismatchError,
    WorldSnapshotError,
)
from manufacturing_simulator.events import (
    EventSpec,
    PayloadValue,
    ScheduledEvent,
    freeze_payload,
)
from manufacturing_simulator.isolation import find_evaluator_field
from manufacturing_simulator.kernel import (
    PROVENANCE,
    ExecutionRecord,
    Kernel,
    RecordOutcome,
    RunStatus,
    TerminationReason,
)
from manufacturing_simulator.operations.config import FacilityConfig
from manufacturing_simulator.operations.facility import (
    OperationalFacility,
)
from manufacturing_simulator.ports import DecisionProvider, OperationalPublisher
from manufacturing_simulator.rng import RandomnessManager, validate_seed
from manufacturing_simulator.scenario import (
    InitialEventSpec,
    KernelScenarioConfig,
    ScenarioEngine,
)
from manufacturing_simulator.serialization import canonical_bytes
from manufacturing_simulator.world_context import (
    SimulatorWorldKind,
    WorldContextRecord,
)

WORLD_SNAPSHOT_SCHEMA = "simulator.world-snapshot.v1"
_ARTIFACT_METADATA = {
    "artifact_type": "simulation_snapshot",
    "artifact_class": "SNAPSHOT_CHECKPOINT",
    "format_version": WORLD_SNAPSHOT_SCHEMA,
    "content_type": "application/json",
}


def _require_ident(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WorldScopeMismatchError(f"{label} must be a nonblank string")
    return value


def _reject_oracle_fields(value: Any, *, where: str) -> None:
    hit = find_evaluator_field(value)
    if hit is not None:
        raise WorldSnapshotError(f"Oracle/evaluator field {hit!r} rejected in {where}")


def assert_world_scope(
    expected_world_id: str,
    target_world_id: object,
    *,
    action: str = "world operation",
) -> str:
    """Fail closed with :class:`WorldScopeMismatchError` if ``target_world_id`` mismatches."""
    expected = _require_ident(expected_world_id, "expected_world_id")
    if not isinstance(target_world_id, str) or not target_world_id.strip():
        raise WorldScopeMismatchError(f"{action}: target world_id is missing or blank")
    if target_world_id != expected:
        raise WorldScopeMismatchError(
            f"{action}: world mismatch (expected {expected!r}, got {target_world_id!r})"
        )
    return target_world_id


@dataclass(frozen=True)
class WorldSnapshotV1:
    """Immutable, content-addressed snapshot of one isolated simulation world."""

    schema_version: str
    snapshot_id: str
    world_id: str
    scenario: dict[str, Any]
    clock_now: int
    next_sequence: int
    queue_events: tuple[dict[str, Any], ...]
    kernel_status: str
    kernel_last_termination: str | None
    kernel_processed: int
    kernel_records: tuple[dict[str, Any], ...]
    world_state: dict[str, Any]
    rng_master_seed: int
    rng_streams: dict[str, dict[str, Any]]
    seed_lineage: tuple[int, ...]
    facility_config: dict[str, Any]
    facility_state: dict[str, Any]
    content_digest: str

    def body_document(self) -> dict[str, Any]:
        """Serialize every deterministic field covered by :attr:`content_digest`."""
        return {
            "schema_version": self.schema_version,
            "snapshot_id": self.snapshot_id,
            "world_id": self.world_id,
            "scenario": self.scenario,
            "clock_now": self.clock_now,
            "next_sequence": self.next_sequence,
            "queue_events": list(self.queue_events),
            "kernel_status": self.kernel_status,
            "kernel_last_termination": self.kernel_last_termination,
            "kernel_processed": self.kernel_processed,
            "kernel_records": list(self.kernel_records),
            "world_state": self.world_state,
            "rng_master_seed": self.rng_master_seed,
            "rng_streams": self.rng_streams,
            "seed_lineage": list(self.seed_lineage),
            "facility_config": self.facility_config,
            "facility_state": self.facility_state,
        }

    def to_document(self) -> dict[str, Any]:
        doc = self.body_document()
        doc["content_digest"] = self.content_digest
        return doc

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> WorldSnapshotV1:
        if not isinstance(document, Mapping):
            raise WorldSnapshotError("snapshot document must be a mapping")
        _reject_oracle_fields(document, where="world snapshot document")
        if document.get("schema_version") != WORLD_SNAPSHOT_SCHEMA:
            raise WorldSnapshotError(
                f"unsupported snapshot schema {document.get('schema_version')!r}"
            )
        try:
            snap = cls(
                schema_version=str(document["schema_version"]),
                snapshot_id=_require_ident(document["snapshot_id"], "snapshot_id"),
                world_id=_require_ident(document["world_id"], "world_id"),
                scenario=dict(cast(Mapping[str, Any], document["scenario"])),
                clock_now=int(document["clock_now"]),
                next_sequence=int(document["next_sequence"]),
                queue_events=tuple(
                    dict(cast(Mapping[str, Any], ev)) for ev in document["queue_events"]
                ),
                kernel_status=str(document["kernel_status"]),
                kernel_last_termination=None
                if document["kernel_last_termination"] is None
                else str(document["kernel_last_termination"]),
                kernel_processed=int(document["kernel_processed"]),
                kernel_records=tuple(
                    dict(cast(Mapping[str, Any], rec))
                    for rec in document["kernel_records"]
                ),
                world_state=dict(cast(Mapping[str, Any], document["world_state"])),
                rng_master_seed=validate_seed(int(document["rng_master_seed"])),
                rng_streams={
                    str(k): dict(cast(Mapping[str, Any], v))
                    for k, v in cast(Mapping[str, Any], document["rng_streams"]).items()
                },
                seed_lineage=tuple(
                    validate_seed(int(s)) for s in document["seed_lineage"]
                ),
                facility_config=dict(
                    cast(Mapping[str, Any], document["facility_config"])
                ),
                facility_state=dict(
                    cast(Mapping[str, Any], document["facility_state"])
                ),
                content_digest=str(document["content_digest"]),
            )
        except WorldScopeMismatchError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise WorldSnapshotError(f"malformed world snapshot: {exc}") from exc
        verify_world_snapshot(snap)
        return snap


@dataclass
class RestoredWorld:
    """Reconstructed isolated world container ready to inspect or step/run."""

    world_id: str
    kernel: Kernel
    facility: OperationalFacility
    facility_config: FacilityConfig


def _compute_digest(body: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_bytes(body)).hexdigest()


def verify_world_snapshot(snapshot: WorldSnapshotV1) -> None:
    """Verify schema, world scope consistency, Oracle absence, and SHA-256 digest."""
    if snapshot.schema_version != WORLD_SNAPSHOT_SCHEMA:
        raise WorldSnapshotError("invalid snapshot schema_version")
    body = snapshot.body_document()
    _reject_oracle_fields(body, where="verified snapshot")
    expected = _compute_digest(body)
    if snapshot.content_digest != expected:
        raise WorldSnapshotError(
            f"snapshot content_digest mismatch: expected {expected}, got {snapshot.content_digest}"
        )
    if snapshot.facility_config.get("world_id") != snapshot.world_id:
        raise WorldScopeMismatchError(
            "snapshot world_id disagrees with facility_config.world_id"
        )


def capture_world_snapshot(
    *,
    world_id: str,
    snapshot_id: str,
    kernel: Kernel,
    facility: OperationalFacility,
    facility_config: FacilityConfig,
    seed_lineage: Sequence[int] = (),
    world_context_registry: Any | None = None,
    world_kind: SimulatorWorldKind = SimulatorWorldKind.PRIMARY,
    simulation_run_id: str | None = None,
    branch_id: str | None = None,
    parent_world_id: str | None = None,
) -> WorldSnapshotV1:
    """Capture a consistent, digest-protected mid-run or boundary world snapshot."""
    _require_ident(snapshot_id, "snapshot_id")
    assert_world_scope(
        world_id, facility_config.world_id, action="capture_world_snapshot"
    )

    status, last_term, processed, records, world_state = kernel.export_runtime_state()
    next_seq, pending_events = kernel.world.queue.export_state()
    cfg = kernel.world.config
    scenario_doc: dict[str, Any] = {
        "scenario_id": cfg.scenario_id,
        "scenario_version": cfg.scenario_version,
        "seed": cfg.seed,
        "simulator_version": cfg.simulator_version,
        "horizon": cfg.horizon,
        "time_unit": cfg.time_unit.value,
        "initial_events": [
            {
                "event_id": ev.event_id,
                "time": ev.time,
                "kind": ev.kind,
                "payload": [[k, v] for k, v in ev.payload],
            }
            for ev in cfg.initial_events
        ],
    }
    queue_docs = tuple(
        {
            "time": ev.time,
            "sequence": ev.sequence,
            "kind": ev.kind,
            "payload": [[k, v] for k, v in ev.payload],
            "event_id": ev.event_id,
        }
        for ev in pending_events
    )
    record_docs = tuple(
        {
            "correlation_id": rec.correlation_id,
            "provenance": rec.provenance,
            "sequence": rec.sequence,
            "time": rec.time,
            "kind": rec.kind,
            "event_id": rec.event_id,
            "payload": [[k, v] for k, v in rec.payload],
            "outcome": rec.outcome.value,
            "error": rec.error,
        }
        for rec in records
    )
    lineage = tuple(seed_lineage) if seed_lineage else (kernel.world.rng.master_seed,)
    fac_cfg_doc = facility_config.to_document()
    fac_state_doc = facility.export_runtime_state()
    rng_streams = kernel.world.rng.export_states()

    body: dict[str, Any] = {
        "schema_version": WORLD_SNAPSHOT_SCHEMA,
        "snapshot_id": snapshot_id,
        "world_id": world_id,
        "scenario": scenario_doc,
        "clock_now": kernel.world.clock.now,
        "next_sequence": next_seq,
        "queue_events": list(queue_docs),
        "kernel_status": status.value,
        "kernel_last_termination": None if last_term is None else last_term.value,
        "kernel_processed": processed,
        "kernel_records": list(record_docs),
        "world_state": world_state,
        "rng_master_seed": kernel.world.rng.master_seed,
        "rng_streams": rng_streams,
        "seed_lineage": list(lineage),
        "facility_config": fac_cfg_doc,
        "facility_state": fac_state_doc,
    }
    _reject_oracle_fields(body, where="capture_world_snapshot")
    if world_context_registry is not None:
        if simulation_run_id is None or branch_id is None:
            raise WorldSnapshotError(
                "world_context_registry requires simulation_run_id and branch_id"
            )
        world_context_registry.register_world(
            WorldContextRecord(
                world_id=world_id,
                world_kind=world_kind,
                simulation_run_id=simulation_run_id,
                branch_id=branch_id,
                parent_world_id=parent_world_id,
            )
        )
    digest = _compute_digest(body)
    return WorldSnapshotV1(
        schema_version=WORLD_SNAPSHOT_SCHEMA,
        snapshot_id=snapshot_id,
        world_id=world_id,
        scenario=scenario_doc,
        clock_now=kernel.world.clock.now,
        next_sequence=next_seq,
        queue_events=queue_docs,
        kernel_status=status.value,
        kernel_last_termination=None if last_term is None else last_term.value,
        kernel_processed=processed,
        kernel_records=record_docs,
        world_state=world_state,
        rng_master_seed=kernel.world.rng.master_seed,
        rng_streams=rng_streams,
        seed_lineage=lineage,
        facility_config=fac_cfg_doc,
        facility_state=fac_state_doc,
        content_digest=digest,
    )


def _decode_initial_events(
    raw: Sequence[Mapping[str, Any]],
) -> tuple[InitialEventSpec, ...]:
    out: list[InitialEventSpec] = []
    for item in raw:
        pairs = tuple((str(k), cast(PayloadValue, v)) for k, v in item["payload"])
        out.append(
            InitialEventSpec(
                event_id=str(item["event_id"]),
                time=int(item["time"]),
                kind=str(item["kind"]),
                payload=pairs,
            )
        )
    return tuple(out)


def _decode_scheduled_events(
    raw: Sequence[Mapping[str, Any]],
) -> tuple[ScheduledEvent, ...]:
    out: list[ScheduledEvent] = []
    for item in raw:
        pairs = tuple((str(k), cast(PayloadValue, v)) for k, v in item["payload"])
        out.append(
            ScheduledEvent(
                time=int(item["time"]),
                sequence=int(item["sequence"]),
                kind=str(item["kind"]),
                payload=freeze_payload(pairs),
                event_id=None if item["event_id"] is None else str(item["event_id"]),
            )
        )
    return tuple(out)


def _decode_records(raw: Sequence[Mapping[str, Any]]) -> tuple[ExecutionRecord, ...]:
    out: list[ExecutionRecord] = []
    for item in raw:
        pairs = tuple((str(k), cast(PayloadValue, v)) for k, v in item["payload"])
        out.append(
            ExecutionRecord(
                correlation_id=str(item["correlation_id"]),
                provenance=str(item.get("provenance", PROVENANCE)),
                sequence=int(item["sequence"]),
                time=int(item["time"]),
                kind=str(item["kind"]),
                event_id=None if item["event_id"] is None else str(item["event_id"]),
                payload=freeze_payload(pairs),
                outcome=RecordOutcome(str(item["outcome"])),
                error=None if item["error"] is None else str(item["error"]),
            )
        )
    return tuple(out)


def _build_world_from_snapshot(
    snapshot: WorldSnapshotV1,
    *,
    target_world_id: str,
    common_random_numbers: bool,
    seed_override: int | None,
    provider: DecisionProvider | None,
    publisher: OperationalPublisher | None,
    horizon_override: int | None = None,
) -> RestoredWorld:
    verify_world_snapshot(snapshot)
    fac_doc = json.loads(json.dumps(snapshot.facility_config))
    fac_doc["world_id"] = target_world_id
    fac_cfg = FacilityConfig.from_document(fac_doc)

    sc = snapshot.scenario
    effective_seed = (
        snapshot.rng_master_seed
        if seed_override is None
        else validate_seed(seed_override)
    )
    sc_horizon = int(sc["horizon"]) if horizon_override is None else horizon_override
    k_cfg = KernelScenarioConfig(
        scenario_id=str(sc["scenario_id"]),
        scenario_version=str(sc["scenario_version"]),
        seed=effective_seed,
        simulator_version=str(sc["simulator_version"]),
        horizon=sc_horizon,
        time_unit=TimeUnit(str(sc["time_unit"])),
        initial_events=_decode_initial_events(sc["initial_events"]),
    )

    facility = OperationalFacility(
        fac_cfg,
        provider=provider,
        publisher=publisher,
    )
    facility.restore_runtime_state(
        json.loads(json.dumps(snapshot.facility_state)),
        target_world_id=target_world_id,
    )

    handlers = facility.handlers()
    world_state = ScenarioEngine(handlers).initialize(k_cfg)
    world_state.clock.restore_now(snapshot.clock_now)
    world_state.queue.restore_state(
        snapshot.next_sequence,
        _decode_scheduled_events(snapshot.queue_events),
    )

    if seed_override is None and common_random_numbers:
        world_state.rng.restore_states(snapshot.rng_streams)
    elif seed_override is None and not common_random_numbers:
        # Derive an independent stream sequence deterministically from the target world name
        derived_seed = int.from_bytes(
            canonical_bytes(
                {"parent_seed": snapshot.rng_master_seed, "world_id": target_world_id}
            )[:8],
            "big",
        )
        world_state = replace(world_state, rng=RandomnessManager(derived_seed))
        # Preserve clock and queue state on the fresh RandomnessManager world
        world_state.clock.restore_now(snapshot.clock_now)
        world_state.queue.restore_state(
            snapshot.next_sequence,
            _decode_scheduled_events(snapshot.queue_events),
        )

    kernel = Kernel(world_state, handlers)
    kernel.restore_runtime_state(
        status=RunStatus(snapshot.kernel_status),
        last_termination=None
        if snapshot.kernel_last_termination is None
        else TerminationReason(snapshot.kernel_last_termination),
        processed=snapshot.kernel_processed,
        records=_decode_records(snapshot.kernel_records),
        world_state=json.loads(json.dumps(snapshot.world_state)),
    )
    return RestoredWorld(
        world_id=target_world_id,
        kernel=kernel,
        facility=facility,
        facility_config=fac_cfg,
    )


def restore_world_snapshot(
    snapshot: WorldSnapshotV1,
    *,
    expected_world_id: str | None = None,
    provider: DecisionProvider | None = None,
    publisher: OperationalPublisher | None = None,
    world_context_registry: Any | None = None,
    simulation_run_id: str | None = None,
    branch_id: str | None = None,
) -> RestoredWorld:
    """Restore an identical primary world from a verified :class:`WorldSnapshotV1`."""
    verify_world_snapshot(snapshot)
    if expected_world_id is not None:
        assert_world_scope(
            expected_world_id, snapshot.world_id, action="restore_world_snapshot"
        )
    if world_context_registry is not None:
        if simulation_run_id is None or branch_id is None:
            raise WorldSnapshotError(
                "world_context_registry requires simulation_run_id and branch_id"
            )
        world_context_registry.resolve(
            world_id=snapshot.world_id,
            simulation_run_id=simulation_run_id,
            branch_id=branch_id,
        )
    return _build_world_from_snapshot(
        snapshot,
        target_world_id=snapshot.world_id,
        common_random_numbers=True,
        seed_override=None,
        provider=provider,
        publisher=publisher,
    )


def fork_isolated_world(
    snapshot: WorldSnapshotV1,
    *,
    fork_world_id: str,
    common_random_numbers: bool = True,
    seed_override: int | None = None,
    provider: DecisionProvider | None = None,
    publisher: OperationalPublisher | None = None,
    extra_events: Sequence[EventSpec] = (),
    horizon_override: int | None = None,
    world_context_registry: Any | None = None,
    world_kind: SimulatorWorldKind = SimulatorWorldKind.WHAT_IF,
    simulation_run_id: str | None = None,
    branch_id: str | None = None,
) -> RestoredWorld:
    """Fork a new isolated child world from ``snapshot`` under a distinct ``fork_world_id``."""
    verify_world_snapshot(snapshot)
    target = _require_ident(fork_world_id, "fork_world_id")
    if target == snapshot.world_id:
        raise WorldScopeMismatchError(
            f"fork_world_id {target!r} must differ from parent world_id {snapshot.world_id!r}"
        )
    if world_context_registry is not None:
        if simulation_run_id is None or branch_id is None:
            raise WorldSnapshotError(
                "world_context_registry requires simulation_run_id and branch_id"
            )
        world_context_registry.fork_world(
            parent_world_id=snapshot.world_id,
            world_id=target,
            world_kind=world_kind,
            simulation_run_id=simulation_run_id,
            branch_id=branch_id,
        )
    restored = _build_world_from_snapshot(
        snapshot,
        target_world_id=target,
        common_random_numbers=common_random_numbers,
        seed_override=seed_override,
        provider=provider,
        publisher=publisher,
        horizon_override=horizon_override,
    )
    for spec in extra_events:
        _reject_oracle_fields(dict(spec.payload), where="fork extra_events")
        payload_dict = dict(spec.payload)
        if "world_id" in payload_dict:
            assert_world_scope(
                target, payload_dict["world_id"], action="fork extra event"
            )
        restored.kernel.schedule(spec)
    return restored


def inject_scoped_event(
    restored_world: RestoredWorld,
    spec: EventSpec,
    *,
    target_world_id: str,
) -> ScheduledEvent:
    """Schedule an external command/event only after verifying exact world scope & Oracle absence."""
    assert_world_scope(
        restored_world.world_id, target_world_id, action="inject_scoped_event"
    )
    payload_dict = dict(spec.payload)
    _reject_oracle_fields(payload_dict, where="inject_scoped_event")
    if "world_id" in payload_dict:
        assert_world_scope(
            restored_world.world_id,
            payload_dict["world_id"],
            action="inject_scoped_event.payload",
        )
    return restored_world.kernel.schedule(spec)


def _snapshot_bytes(snapshot: WorldSnapshotV1) -> bytes:
    return canonical_bytes(snapshot.to_document()) + b"\n"


def write_world_snapshot(snapshot: WorldSnapshotV1, path: Path) -> Path:
    """Persist a verified snapshot atomically with canonical JSON and SHA-256 digest."""
    verify_world_snapshot(snapshot)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = _snapshot_bytes(snapshot)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)
    return path


def read_world_snapshot(path: Path) -> WorldSnapshotV1:
    """Load a snapshot file and fail closed on tamper, corruption, or Oracle fields."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorldSnapshotError(f"unreadable world snapshot {path}: {exc}") from exc
    return WorldSnapshotV1.from_document(doc)


def write_world_snapshot_artifact(
    snapshot: WorldSnapshotV1,
    store: ArtifactStore,
    *,
    simulation_run_id: str | None = None,
    branch_id: str | None = None,
    retention_class: str = "RC-B",
) -> ArtifactReference:
    """Store a verified snapshot as a new immutable artifact and return its reference.

    The snapshot holds hidden physical state (equipment health, RNG positions), so the
    artifact is classified ``SENSITIVE``.
    """
    verify_world_snapshot(snapshot)
    try:
        return store.store(
            _snapshot_bytes(snapshot),
            artifact_type=_ARTIFACT_METADATA["artifact_type"],
            artifact_class=_ARTIFACT_METADATA["artifact_class"],
            format_version=_ARTIFACT_METADATA["format_version"],
            content_type=_ARTIFACT_METADATA["content_type"],
            retention_class=retention_class,
            logical_owner="manufacturing-simulator",
            producer={
                "service": "manufacturing-simulator",
                "version": str(snapshot.scenario["simulator_version"]),
            },
            classification="SENSITIVE",
            context={
                "world_id": snapshot.world_id,
                "simulation_run_id": simulation_run_id,
                "branch_id": branch_id,
            },
        )
    except (StoreError, IntegrityError, InvalidReferenceError, ValueError) as exc:
        raise WorldSnapshotError(f"world snapshot artifact not stored: {exc}") from exc


def read_world_snapshot_artifact(
    reference: ArtifactReference,
    store: ArtifactStore,
    *,
    expected_world_id: str | None = None,
) -> WorldSnapshotV1:
    """Load a snapshot artifact and fail closed on any reference or content mismatch."""
    if not isinstance(reference, ArtifactReference):
        raise WorldSnapshotError("snapshot artifact requires an ArtifactReference")
    try:
        # The registry's view, when the store has one, not the caller's copy.
        current = store.current(ArtifactReference.from_dict(reference.data))
        current.require_consumable()
    except (StoreError, IntegrityError, InvalidReferenceError) as exc:
        raise WorldSnapshotError(f"unusable snapshot artifact: {exc}") from exc
    for field, expected in _ARTIFACT_METADATA.items():
        if current.data[field] != expected:
            raise WorldSnapshotError(
                f"snapshot artifact {field} must be {expected!r}, "
                f"got {current.data[field]!r}"
            )
    context_world = cast(dict[str, str | None], current.data["context"])["world_id"]
    world_id = assert_world_scope(
        cast(str, context_world if expected_world_id is None else expected_world_id),
        context_world,
        action="read_world_snapshot_artifact",
    )
    try:
        snapshot = WorldSnapshotV1.from_document(json.loads(store.read(current)))
    except (StoreError, IntegrityError) as exc:
        raise WorldSnapshotError(f"unreadable snapshot artifact: {exc}") from exc
    except (
        AttributeError,
        OverflowError,
        RecursionError,
        ValueError,
        CanonicalizationError,
    ) as exc:
        raise WorldSnapshotError(f"malformed world snapshot artifact: {exc}") from exc
    assert_world_scope(
        world_id, snapshot.world_id, action="read_world_snapshot_artifact"
    )
    return snapshot
