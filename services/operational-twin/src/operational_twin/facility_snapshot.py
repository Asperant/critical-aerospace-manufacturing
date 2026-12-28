"""Validated Core facility snapshot bootstrap and conservative event recovery."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

from jsonschema import Draft202012Validator, FormatChecker


class FacilitySnapshotError(ValueError):
    """A snapshot is invalid, stale, conflicting, or unavailable for read."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class FacilitySnapshotSource(Protocol):
    """Authenticated Core read adapter; implementations own transport identity."""

    def read_current(
        self,
        *,
        world_id: str,
        branch_id: str,
        simulation_run_id: str | None,
        correlation_id: str,
        causation_id: str | None,
        trace_id: str,
    ) -> Mapping[str, Any]: ...


def reconcile_current_facility_snapshot(
    *,
    store: FacilitySnapshotStore,
    source: FacilitySnapshotSource,
    connect: Callable[[], Any],
    world_id: str,
    branch_id: str,
    simulation_run_id: str | None,
    correlation_id: str,
    causation_id: str | None,
    trace_id: str,
) -> Literal["APPLIED", "UNCHANGED"]:
    """Fetch one authenticated Core cut and atomically reconcile Twin's projection.

    The source adapter must authenticate as an authorized internal service and
    bind the supplied world/run/branch and trace context. No payload field can
    replace that request scope. A missing or invalid source response leaves the
    existing Twin cut untouched and raises; a later retry must fetch a new cut.
    """
    required = (world_id, branch_id, correlation_id, trace_id)
    if any(not isinstance(value, str) or not value.strip() for value in required):
        raise FacilitySnapshotError("RECONCILIATION_SCOPE_REQUIRED")
    if causation_id is not None and (
        not isinstance(causation_id, str) or not causation_id.strip()
    ):
        raise FacilitySnapshotError("RECONCILIATION_CAUSATION_INVALID")
    if simulation_run_id is not None and (
        not isinstance(simulation_run_id, str) or not simulation_run_id.strip()
    ):
        raise FacilitySnapshotError("RECONCILIATION_SCOPE_REQUIRED")
    document = source.read_current(
        world_id=world_id,
        branch_id=branch_id,
        simulation_run_id=simulation_run_id,
        correlation_id=correlation_id,
        causation_id=causation_id,
        trace_id=trace_id,
    )
    with connect() as connection, connection.transaction():
        return store.replace(
            connection,
            document,
            expected_world_id=world_id,
            expected_branch_id=branch_id,
            expected_simulation_run_id=simulation_run_id,
        )


def _default_schema_path() -> Path:
    candidates = (
        Path(__file__).resolve().parents[4]
        / "services/manufacturing-core/contracts/v1/facility-state-snapshot.v1.schema.json",
        Path(
            "/app/services/manufacturing-core/contracts/v1/facility-state-snapshot.v1.schema.json"
        ),
    )
    return next(
        (candidate for candidate in candidates if candidate.is_file()), candidates[0]
    )


class FacilitySnapshotStore:
    """Persist one rebuildable, world/branch-scoped Core snapshot projection.

    A delivered operational event invalidates the bootstrap cut. The consumer
    must query Core again before readers can call that cut current; event data
    is never silently joined across unrelated revisions.
    """

    def __init__(self, schema_path: Path | None = None) -> None:
        path = schema_path or _default_schema_path()
        try:
            schema = json.loads(path.read_text(encoding="utf-8"))
            self._validator = Draft202012Validator(
                schema, format_checker=FormatChecker()
            )
        except (OSError, ValueError) as exc:
            raise FacilitySnapshotError("FACILITY_SCHEMA_UNAVAILABLE") from exc

    def validate(
        self,
        document: object,
        *,
        expected_world_id: str,
        expected_branch_id: str,
        expected_simulation_run_id: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(document, Mapping):
            raise FacilitySnapshotError("SNAPSHOT_OBJECT_REQUIRED")
        errors = sorted(
            self._validator.iter_errors(document), key=lambda error: list(error.path)
        )
        if errors:
            raise FacilitySnapshotError("SNAPSHOT_CONTRACT_INVALID")
        snapshot = dict(document)
        context = snapshot["simulation_context"]
        if (
            snapshot["world_id"] != expected_world_id
            or context["branch_id"] != expected_branch_id
            or (
                expected_simulation_run_id is not None
                and context["run_id"] != expected_simulation_run_id
            )
        ):
            raise FacilitySnapshotError("SNAPSHOT_SCOPE_MISMATCH")
        self._validate_provenance(snapshot)
        if snapshot["freshness"]["status"] != "FRESH" or snapshot["completeness"][
            "status"
        ] not in {"COMPLETE", "PARTIAL"}:
            raise FacilitySnapshotError("SNAPSHOT_NOT_CURRENT")
        valid_until = snapshot["freshness"]["valid_until"]
        if valid_until is not None:
            expiry = datetime.fromisoformat(valid_until.replace("Z", "+00:00"))
            if expiry <= datetime.now(UTC):
                raise FacilitySnapshotError("SNAPSHOT_FRESHNESS_EXPIRED")
        return snapshot

    @staticmethod
    def _validate_provenance(snapshot: Mapping[str, Any]) -> None:
        sources = snapshot["sources"]
        source_by_id = {source["source_id"]: source for source in sources}
        if len(source_by_id) != len(sources):
            raise FacilitySnapshotError("SNAPSHOT_SOURCE_IDENTITY_CONFLICT")
        for entity_kind in ("equipment", "lots"):
            for entity in snapshot[entity_kind]:
                provenance = entity["provenance"]
                if any(source_id not in source_by_id for source_id in provenance):
                    raise FacilitySnapshotError("SNAPSHOT_SOURCE_REFERENCE_MISSING")
                referenced = [source_by_id[source_id] for source_id in provenance]
                if entity.get("core_revision") is not None and not any(
                    source["authority"] == "CORE_CANONICAL"
                    and source["revision"] == entity["core_revision"]
                    for source in referenced
                ):
                    raise FacilitySnapshotError("SNAPSHOT_CORE_REVISION_UNBOUND")
                if entity.get("simulator_revision") is not None and not any(
                    source["authority"] == "SIMULATOR_PHYSICAL"
                    and source["revision"] == entity["simulator_revision"]
                    for source in referenced
                ):
                    raise FacilitySnapshotError("SNAPSHOT_SIMULATOR_REVISION_UNBOUND")
        if snapshot["completeness"]["status"] != "COMPLETE":
            return
        for entity in snapshot["equipment"]:
            if entity["simulator_revision"] is None or not any(
                source_by_id[source_id]["authority"] == "SIMULATOR_PHYSICAL"
                for source_id in entity["provenance"]
            ):
                raise FacilitySnapshotError("SNAPSHOT_EQUIPMENT_AUTHORITY_MISSING")
        for lot in snapshot["lots"]:
            sources_for_lot = [
                source_by_id[source_id] for source_id in lot["provenance"]
            ]
            core = [
                source
                for source in sources_for_lot
                if source["authority"] == "CORE_CANONICAL"
                and source["revision"] == lot["core_revision"]
            ]
            physical = [
                source
                for source in sources_for_lot
                if source["authority"] == "SIMULATOR_PHYSICAL"
                and source["revision"] == lot["simulator_revision"]
            ]
            if (
                not core
                or not physical
                or core[0]["correspondence_id"] is None
                or core[0]["correspondence_id"] != physical[0]["correspondence_id"]
            ):
                raise FacilitySnapshotError(
                    "SNAPSHOT_LOT_REVISION_CORRESPONDENCE_MISSING"
                )

    def replace(
        self,
        connection: Any,
        document: object,
        *,
        expected_world_id: str,
        expected_branch_id: str,
        expected_simulation_run_id: str | None = None,
    ) -> Literal["APPLIED", "UNCHANGED"]:
        snapshot = self.validate(
            document,
            expected_world_id=expected_world_id,
            expected_branch_id=expected_branch_id,
            expected_simulation_run_id=expected_simulation_run_id,
        )
        self._lock_scope(connection, expected_world_id, expected_branch_id)
        snapshot_time = datetime.fromisoformat(
            snapshot["snapshot_time"].replace("Z", "+00:00")
        )
        latest_event = connection.execute(
            "SELECT updated_at FROM twin.projection_revision "
            "WHERE world_id=%s AND branch_id=%s",
            (expected_world_id, expected_branch_id),
        ).fetchone()
        if latest_event is not None and snapshot_time <= latest_event["updated_at"]:
            raise FacilitySnapshotError("SNAPSHOT_PREDATES_TWIN_EVENT_CUT")
        pending_gap = connection.execute(
            "SELECT 1 FROM twin.projection_gap "
            "WHERE world_id=%s AND branch_id=%s LIMIT 1",
            (expected_world_id, expected_branch_id),
        ).fetchone()
        if pending_gap is not None:
            raise FacilitySnapshotError("SNAPSHOT_TWIN_PROJECTION_GAP_UNRESOLVED")
        current = connection.execute(
            "SELECT snapshot_revision, snapshot_time, projection_status, "
            "freshness_status, completeness_status, document "
            "FROM twin.facility_snapshot WHERE world_id=%s AND branch_id=%s FOR UPDATE",
            (expected_world_id, expected_branch_id),
        ).fetchone()
        if current is not None:
            if current["snapshot_revision"] == snapshot["snapshot_revision"]:
                current_document = current["document"]
                if isinstance(current_document, str):
                    current_document = json.loads(current_document)
                if current_document == snapshot:
                    if current["projection_status"] == "FRESH":
                        return "UNCHANGED"
                    raise FacilitySnapshotError(
                        "SNAPSHOT_REQUIRES_NEWER_RECONCILIATION"
                    )
                if (
                    current["projection_status"] == "STALE"
                    and current["freshness_status"] == "FRESH"
                    and current["completeness_status"] == "COMPLETE"
                    and self._same_snapshot_facts(current_document, snapshot)
                ):
                    connection.execute(
                        "UPDATE twin.facility_snapshot SET snapshot_time=%s, "
                        "freshness_status=%s, completeness_status=%s, "
                        "projection_status='FRESH', document=%s::jsonb, updated_at=now() "
                        "WHERE world_id=%s AND branch_id=%s AND snapshot_revision=%s "
                        "AND projection_status='STALE'",
                        (
                            snapshot["snapshot_time"],
                            snapshot["freshness"]["status"],
                            snapshot["completeness"]["status"],
                            json.dumps(snapshot, sort_keys=True, separators=(",", ":")),
                            expected_world_id,
                            expected_branch_id,
                            snapshot["snapshot_revision"],
                        ),
                    )
                    return "APPLIED"
                raise FacilitySnapshotError("SNAPSHOT_REVISION_CONFLICT")
            if snapshot_time <= current["snapshot_time"]:
                raise FacilitySnapshotError("SNAPSHOT_ORDER_CONFLICT")
        connection.execute(
            "INSERT INTO twin.facility_snapshot ("
            "world_id, branch_id, simulation_run_id, snapshot_revision, snapshot_time, "
            "freshness_status, completeness_status, projection_status, document"
            ") VALUES (%s, %s, %s, %s, %s, %s, %s, 'FRESH', %s::jsonb) "
            "ON CONFLICT (world_id, branch_id) DO UPDATE SET "
            "simulation_run_id=EXCLUDED.simulation_run_id, "
            "snapshot_revision=EXCLUDED.snapshot_revision, "
            "snapshot_time=EXCLUDED.snapshot_time, "
            "freshness_status=EXCLUDED.freshness_status, "
            "completeness_status=EXCLUDED.completeness_status, "
            "projection_status='FRESH', document=EXCLUDED.document, updated_at=now()",
            (
                expected_world_id,
                expected_branch_id,
                snapshot["simulation_context"]["run_id"],
                snapshot["snapshot_revision"],
                snapshot["snapshot_time"],
                snapshot["freshness"]["status"],
                snapshot["completeness"]["status"],
                json.dumps(snapshot, sort_keys=True, separators=(",", ":")),
            ),
        )
        return "APPLIED"

    @staticmethod
    def _same_snapshot_facts(current: object, refreshed: Mapping[str, Any]) -> bool:
        """Compare a revalidated cut while ignoring observation-time metadata.

        A Core query can refresh the validity window and observation timestamps
        without changing the underlying source revisions. The revision remains
        authoritative for facts; every other semantic field must still match.
        """
        if not isinstance(current, Mapping):
            return False

        def facts(value: Mapping[str, Any]) -> dict[str, Any]:
            normalized = {
                key: item
                for key, item in value.items()
                if key not in {"snapshot_time", "as_of", "freshness"}
            }
            # Core timestamps these source observations at query time. With
            # unchanged source revisions and correspondence, a refreshed
            # observation time does not change the represented source facts.
            sources = normalized.get("sources")
            if isinstance(sources, list):
                normalized["sources"] = [
                    {key: item for key, item in source.items() if key != "effective_at"}
                    if isinstance(source, Mapping)
                    else source
                    for source in sources
                ]
            return normalized

        return facts(current) == facts(refreshed)

    @staticmethod
    def invalidate(connection: Any, *, world_id: str, branch_id: str) -> None:
        FacilitySnapshotStore._lock_scope(connection, world_id, branch_id)
        connection.execute(
            "UPDATE twin.facility_snapshot SET projection_status='STALE', "
            "updated_at=now() WHERE world_id=%s AND branch_id=%s",
            (world_id, branch_id),
        )

    @staticmethod
    def _lock_scope(connection: Any, world_id: str, branch_id: str) -> None:
        lock_key = json.dumps(
            ["facility-snapshot", world_id, branch_id], separators=(",", ":")
        )
        connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (lock_key,)
        )

    def read_current(
        self,
        connection: Any,
        *,
        world_id: str,
        branch_id: str,
        simulation_run_id: str | None = None,
    ) -> dict[str, Any]:
        revision = connection.execute(
            "SELECT status FROM twin.projection_revision "
            "WHERE world_id=%s AND branch_id=%s",
            (world_id, branch_id),
        ).fetchone()
        if revision is None or revision["status"] != "FRESH":
            raise FacilitySnapshotError("SNAPSHOT_TWIN_PROJECTION_NOT_FRESH")
        row = connection.execute(
            "SELECT document, projection_status, freshness_status, completeness_status, "
            "snapshot_revision, simulation_run_id "
            "FROM twin.facility_snapshot WHERE world_id=%s AND branch_id=%s",
            (world_id, branch_id),
        ).fetchone()
        if row is None:
            raise FacilitySnapshotError("SNAPSHOT_NOT_FOUND")
        if (
            row["projection_status"] != "FRESH"
            or row["freshness_status"] != "FRESH"
            or row["completeness_status"] != "COMPLETE"
        ):
            raise FacilitySnapshotError("SNAPSHOT_NOT_COMPLETE_AND_CURRENT")
        value = row["document"]
        if isinstance(value, str):
            value = json.loads(value)
        if not isinstance(value, dict):
            raise FacilitySnapshotError("SNAPSHOT_DOCUMENT_INVALID")
        snapshot = self.validate(
            value,
            expected_world_id=world_id,
            expected_branch_id=branch_id,
            expected_simulation_run_id=simulation_run_id,
        )
        if snapshot["snapshot_revision"] != row["snapshot_revision"]:
            raise FacilitySnapshotError("SNAPSHOT_REVISION_MISMATCH")
        if snapshot["simulation_context"]["run_id"] != row["simulation_run_id"]:
            raise FacilitySnapshotError("SNAPSHOT_RUN_BINDING_MISMATCH")
        if snapshot["freshness"]["valid_until"] is None:
            raise FacilitySnapshotError("SNAPSHOT_FRESHNESS_BOUND_REQUIRED")
        return snapshot
