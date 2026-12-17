"""Versioned, durable transport for Simulator-owned physical observations.

The store persists only allow-listed operational facts plus deterministic replay
inputs and digests. It carries no Core state, credentials, or Oracle labels.
Callers own the database transaction and role; this module never commits.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, is_dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from manufacturing_simulator.isolation import find_evaluator_field
from manufacturing_simulator.operations.physical import PhysicalFacilityView

CONTRACT_VERSION = "simulator.physical-facility-state.v1"


class PhysicalStateStoreError(ValueError):
    """Stable error raised when a snapshot cannot be safely persisted/read."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ReplayCheckpointV1:
    """Inputs sufficient to replay the Simulator to this physical state cut."""

    scenario: Mapping[str, Any]
    seed: int
    processed_events: int
    event_sequence_digest: str
    final_state_digest: str


def _json_value(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return _json_value(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_json_value(item) for item in value]
    if isinstance(value, StrEnum):
        return value.value
    if value is None or type(value) in (str, int, float, bool):
        return value
    raise PhysicalStateStoreError("UNSUPPORTED_SNAPSHOT_VALUE")


def physical_state_document_v1(
    view: PhysicalFacilityView,
    checkpoint: ReplayCheckpointV1,
    *,
    captured_at: datetime | None = None,
) -> dict[str, Any]:
    """Build the exact v1 transport document from a physical view and replay cut."""
    if not isinstance(view, PhysicalFacilityView):
        raise PhysicalStateStoreError("PHYSICAL_VIEW_REQUIRED")
    if not isinstance(checkpoint, ReplayCheckpointV1):
        raise PhysicalStateStoreError("REPLAY_CHECKPOINT_REQUIRED")
    if (
        not view.world_id.strip()
        or not view.simulation_run_id.strip()
        or not view.branch_id.strip()
        or not view.state_revision.strip()
    ):
        raise PhysicalStateStoreError("SNAPSHOT_BINDING_INCOMPLETE")
    if type(checkpoint.seed) is not int or checkpoint.seed < 0:
        raise PhysicalStateStoreError("REPLAY_SEED_INVALID")
    if type(checkpoint.processed_events) is not int or checkpoint.processed_events < 0:
        raise PhysicalStateStoreError("REPLAY_EVENT_COUNT_INVALID")
    if find_evaluator_field(checkpoint.scenario) is not None:
        raise PhysicalStateStoreError("EVALUATOR_DATA_FORBIDDEN")
    at = captured_at or datetime.now(UTC)
    if at.tzinfo is None or at.utcoffset() is None:
        raise PhysicalStateStoreError("CAPTURE_TIME_MUST_BE_AWARE")
    document = {
        "contract_version": CONTRACT_VERSION,
        "world_id": view.world_id,
        "simulation_run_id": view.simulation_run_id,
        "branch_id": view.branch_id,
        "state_revision": view.state_revision,
        "simulation_time": view.simulation_time,
        "captured_at": at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "lots": _json_value(view.lots),
        "equipment": _json_value(view.equipment),
        "replay_checkpoint": {
            "scenario": _json_value(checkpoint.scenario),
            "seed": checkpoint.seed,
            "processed_events": checkpoint.processed_events,
            "event_sequence_digest": checkpoint.event_sequence_digest,
            "final_state_digest": checkpoint.final_state_digest,
        },
    }
    if not document["lots"] and not document["equipment"]:
        raise PhysicalStateStoreError("EMPTY_PHYSICAL_STATE")
    return document


def persist_physical_state_v1(connection: object, document: Mapping[str, Any]) -> str:
    """Append one immutable snapshot; duplicate revision content must be identical."""
    if not hasattr(connection, "execute"):
        raise PhysicalStateStoreError("DATABASE_CONNECTION_REQUIRED")
    required = {
        "contract_version",
        "world_id",
        "simulation_run_id",
        "branch_id",
        "state_revision",
        "simulation_time",
        "captured_at",
        "lots",
        "equipment",
        "replay_checkpoint",
    }
    if (
        set(document) != required
        or document.get("contract_version") != CONTRACT_VERSION
    ):
        raise PhysicalStateStoreError("SNAPSHOT_CONTRACT_INVALID")
    if not all(
        isinstance(document[name], str) and document[name].strip()
        for name in (
            "world_id",
            "simulation_run_id",
            "branch_id",
            "state_revision",
            "captured_at",
        )
    ):
        raise PhysicalStateStoreError("SNAPSHOT_BINDING_INCOMPLETE")
    if type(document["simulation_time"]) is not int or document["simulation_time"] < 0:
        raise PhysicalStateStoreError("SNAPSHOT_TIME_INVALID")
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    try:
        inserted = connection.execute(  # type: ignore[attr-defined]
            "INSERT INTO simulator.physical_state_snapshot "
            "(world_id, simulation_run_id, branch_id, state_revision, "
            "simulation_time, captured_at, payload, payload_sha256) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s) "
            "ON CONFLICT (world_id, simulation_run_id, branch_id, state_revision) "
            "DO NOTHING RETURNING payload_sha256",
            (
                document["world_id"],
                document["simulation_run_id"],
                document["branch_id"],
                document["state_revision"],
                document["simulation_time"],
                document["captured_at"],
                canonical,
                digest,
            ),
        ).fetchone()
        if inserted is not None:
            return digest
        existing = connection.execute(  # type: ignore[attr-defined]
            "SELECT payload_sha256 FROM simulator.physical_state_snapshot "
            "WHERE world_id=%s AND simulation_run_id=%s AND branch_id=%s "
            "AND state_revision=%s",
            (
                document["world_id"],
                document["simulation_run_id"],
                document["branch_id"],
                document["state_revision"],
            ),
        ).fetchone()
    except PhysicalStateStoreError:
        raise
    except Exception as exc:
        raise PhysicalStateStoreError("SNAPSHOT_PERSISTENCE_FAILED") from exc
    if existing is None:
        raise PhysicalStateStoreError("SNAPSHOT_PERSISTENCE_UNCONFIRMED")
    if existing["payload_sha256"] != digest:
        raise PhysicalStateStoreError("REVISION_CONTENT_CONFLICT")
    return digest


def read_latest_physical_state_v1(
    connection: object,
    *,
    world_id: str,
    simulation_run_id: str,
    branch_id: str,
) -> dict[str, Any] | None:
    """Read the latest exact world/run/branch cut without selecting another run."""
    if not all(
        isinstance(value, str) and value.strip()
        for value in (world_id, simulation_run_id, branch_id)
    ):
        raise PhysicalStateStoreError("SNAPSHOT_BINDING_INCOMPLETE")
    if not hasattr(connection, "execute"):
        raise PhysicalStateStoreError("DATABASE_CONNECTION_REQUIRED")
    try:
        row = connection.execute(  # type: ignore[attr-defined]
            "SELECT payload, payload_sha256 FROM simulator.physical_state_snapshot "
            "WHERE world_id=%s AND simulation_run_id=%s AND branch_id=%s "
            "ORDER BY simulation_time DESC, captured_at DESC LIMIT 1",
            (world_id, simulation_run_id, branch_id),
        ).fetchone()
    except Exception as exc:
        raise PhysicalStateStoreError("SNAPSHOT_READ_FAILED") from exc
    if row is None:
        return None
    payload = row["payload"]
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise PhysicalStateStoreError("SNAPSHOT_PAYLOAD_INVALID") from exc
    if not isinstance(payload, dict):
        raise PhysicalStateStoreError("SNAPSHOT_PAYLOAD_INVALID")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    if hashlib.sha256(canonical.encode("utf-8")).hexdigest() != row["payload_sha256"]:
        raise PhysicalStateStoreError("SNAPSHOT_DIGEST_MISMATCH")
    if (
        payload.get("contract_version") != CONTRACT_VERSION
        or payload.get("world_id") != world_id
        or payload.get("simulation_run_id") != simulation_run_id
        or payload.get("branch_id") != branch_id
    ):
        raise PhysicalStateStoreError("SNAPSHOT_BINDING_MISMATCH")
    return payload
