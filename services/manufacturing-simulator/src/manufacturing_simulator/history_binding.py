"""Exact Core-reference binding for additive operational-history export v3.

Snapshots must come from the authenticated Core query adapter. Content digests
are checked for integrity but are not treated as signatures, freshness evidence,
or authority. Only exact identifier/revision matches are attached to events.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any, TypedDict, cast

from manufacturing_simulator.scenario_library import (
    ExportedEvent,
    HistoryRecord,
    ScenarioLibraryError,
    ScenarioVersion,
    SeedSet,
    export_operational_history,
)
from manufacturing_simulator.serialization import canonical_bytes

# Only this scenario family publishes its configured lot deadlines in v3 history.
M2_TARDINESS_COHORT_FAMILY = "core-bound-m2-tardiness-cohort"
M2_TARDINESS_DUE_AT_SOURCE = "SIMULATOR_SCENARIO_CONFIG"


class CoreSnapshot(TypedDict):
    """JSON-decoded core.simulator-identity-snapshot.v1 response."""

    contract_version: str
    world_id: str
    simulation_run_id: str
    branch_id: str
    core_snapshot_digest: str
    order: dict[str, Any]
    product_family: dict[str, Any] | None
    route: dict[str, Any]
    lots: list[dict[str, Any]]
    components: list[dict[str, Any]]
    equipment: list[dict[str, Any]]


class CoreRef(TypedDict):
    id: str
    revision: str


def _wire_revision_sha256(digest: str) -> str:
    """Return the schema's prefixed SHA-256 form without double-prefixing."""
    return digest if digest.startswith("sha256:") else f"sha256:{digest}"


def simulation_run_id_for(
    scenario: ScenarioVersion,
    seed_set: SeedSet,
    *,
    seed: int,
    branch_id: str,
) -> str:
    """Return the deterministic run identity used by history export v3."""
    if seed not in seed_set.seeds:
        raise ScenarioLibraryError("seed is not a member of the declared SeedSet")
    if not isinstance(branch_id, str) or not branch_id.strip():
        raise ScenarioLibraryError("branch_id is required")
    identity: dict[str, str | int] = {
        "scenario_id": scenario.scenario_id,
        "scenario_version": scenario.version,
        "seed_set_id": seed_set.seed_set_id,
        "seed_set_version": seed_set.version,
        "seed": seed,
        "world_id": scenario.facility.world_id,
        "branch_id": branch_id,
        "simulator_version": scenario.simulator_version,
        "scenario_revision_sha256": scenario.config_sha256,
    }
    return "simrun-sha256:" + hashlib.sha256(canonical_bytes(identity)).hexdigest()


def _dict(value: object, where: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ScenarioLibraryError(f"invalid Core snapshot: {where} must be an object")
    return cast(dict[str, Any], dict(value))


def _digest_snapshot(snapshot: CoreSnapshot) -> None:
    expected_keys = {
        "contract_version",
        "world_id",
        "simulation_run_id",
        "branch_id",
        "core_snapshot_digest",
        "order",
        "product_family",
        "route",
        "lots",
        "components",
        "equipment",
    }
    if (
        set(snapshot) != expected_keys
        or snapshot["contract_version"] != "core.simulator-identity-snapshot.v1"
    ):
        raise ScenarioLibraryError("invalid Core snapshot contract")
    content = {
        key: snapshot[key]
        for key in (
            "world_id",
            "simulation_run_id",
            "branch_id",
            "order",
            "product_family",
            "route",
            "lots",
            "components",
            "equipment",
        )
    }
    expected = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(content, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    )
    if snapshot["core_snapshot_digest"] != expected:
        raise ScenarioLibraryError("Core snapshot content digest mismatch")


def _ref(value: Mapping[str, Any]) -> CoreRef:
    identity, revision = value.get("id"), value.get("revision")
    if (
        not isinstance(identity, str)
        or not identity
        or not isinstance(revision, str)
        or not revision
    ):
        raise ScenarioLibraryError("invalid Core entity identity/revision")
    return {"id": identity, "revision": revision}


def _valid_ref(value: object, *, expected_id: str | None = None) -> bool:
    if not isinstance(value, Mapping):
        return False
    ref_id = value.get("id")
    revision = value.get("revision")
    if (
        not isinstance(ref_id, str)
        or not ref_id
        or not isinstance(revision, str)
        or not revision
    ):
        return False
    return not (expected_id is not None and ref_id != expected_id)


def _lot_record_canonically_bound(record: Mapping[str, Any]) -> bool:
    refs = record.get("canonical_references")
    event = record.get("event")
    if not isinstance(refs, Mapping) or not isinstance(event, Mapping):
        return False
    attrs = event.get("attributes")
    if not isinstance(attrs, Mapping):
        return False
    lot_id = attrs.get("lot_id")
    if not isinstance(lot_id, str) or not lot_id:
        return False
    snapshot_digest = record.get("core_snapshot_digest")
    if (
        not isinstance(snapshot_digest, str)
        or not snapshot_digest
        or refs.get("core_snapshot_digest") != snapshot_digest
    ):
        return False
    if not (
        _valid_ref(refs.get("product_family"))
        and _valid_ref(refs.get("lot"), expected_id=lot_id)
        and _valid_ref(refs.get("route"))
    ):
        return False
    route_step = attrs.get("route_step")
    if isinstance(route_step, str) and not _valid_ref(
        refs.get("operation"), expected_id=route_step
    ):
        return False
    machine_id = attrs.get("machine_id")
    if isinstance(machine_id, str) and not _valid_ref(
        refs.get("resource"), expected_id=machine_id
    ):
        return False
    if event.get("kind") == "PROCESS_COMPLETED" or isinstance(
        attrs.get("serialized_component_id"), str
    ):
        return refs.get("binding_status") == "BOUND"
    return True


def _run_canonically_bound(run_records: list[dict[str, Any]]) -> bool:
    lot_records = [
        record
        for record in run_records
        if cast(
            dict[str, str], cast(dict[str, Any], record["event"]).get("attributes", {})
        ).get("lot_id")
    ]
    if not lot_records or not all(
        _lot_record_canonically_bound(r) for r in lot_records
    ):
        return False
    component_ops = [
        record
        for record in lot_records
        if record["event"].get("kind") == "PROCESS_COMPLETED"
    ]
    return bool(component_ops) and all(
        r["canonical_references"]["binding_status"] == "BOUND" for r in component_ops
    )


def export_operational_history_v3(
    scenario: ScenarioVersion,
    seed_set: SeedSet,
    *,
    branch_id: str,
    core_snapshots: Iterable[CoreSnapshot] = (),
    max_events: int = 100_000,
) -> dict[str, Any]:
    """Export history with optional exact, authenticated Core query references.

    A Core snapshot is usable only for the generated run's exact world, run and
    branch. Simulator lot/route/resource identifiers must equal Core identifiers.
    Lot-level events never inherit serialized-component identities; Vision events
    remain a separate contract and are not synthesized here.
    """
    if not isinstance(branch_id, str) or not branch_id.strip():
        raise ScenarioLibraryError("branch_id is required")
    source = export_operational_history(scenario, seed_set, max_events=max_events)
    wire_revision = _wire_revision_sha256(scenario.config_sha256)
    wire_scenario = {
        **cast(dict[str, Any], source["scenario"]),
        "config_sha256": wire_revision,
    }
    if scenario.component_bindings:
        components_by_lot = dict(scenario.component_bindings)
        expanded_records: list[HistoryRecord] = []
        for raw_record in source["records"]:
            record = cast(HistoryRecord, raw_record)
            event = cast(ExportedEvent, record["event"])
            attributes = cast(dict[str, str], event.get("attributes", {}))
            lot_id = attributes.get("lot_id")
            component_ids = (
                components_by_lot.get(lot_id, ()) if lot_id is not None else ()
            )
            if event.get("kind") != "PROCESS_COMPLETED" or not component_ids:
                expanded_records.append(record)
                continue
            for component_id in component_ids:
                component_event: ExportedEvent = {
                    **event,
                    "attributes": {
                        **attributes,
                        "serialized_component_id": component_id,
                    },
                }
                expanded_records.append({**record, "event": component_event})
        source["records"] = expanded_records
    snapshots_by_context: dict[tuple[str, str, str], list[CoreSnapshot]] = {}
    for raw_snapshot in core_snapshots:
        snapshot = cast(CoreSnapshot, _dict(raw_snapshot, "root"))
        _digest_snapshot(snapshot)
        context = (
            snapshot["world_id"],
            snapshot["simulation_run_id"],
            snapshot["branch_id"],
        )
        snapshots_by_context.setdefault(context, []).append(snapshot)

    configured_due_at = (
        {lot.lot_id: lot.due_at for lot in scenario.facility.lots}
        if scenario.family == M2_TARDINESS_COHORT_FAMILY
        else {}
    )
    source_runs = {int(run["seed"]): run for run in source["runs"]}
    runs: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    for seed in seed_set.seeds:
        source_run = source_runs[seed]
        identity: dict[str, str | int] = {
            "scenario_id": scenario.scenario_id,
            "scenario_version": scenario.version,
            "seed_set_id": seed_set.seed_set_id,
            "seed_set_version": seed_set.version,
            "seed": seed,
            "world_id": scenario.facility.world_id,
            "branch_id": branch_id,
            "simulator_version": scenario.simulator_version,
            "scenario_revision_sha256": wire_revision,
        }
        run_id = simulation_run_id_for(
            scenario, seed_set, seed=seed, branch_id=branch_id
        )
        context = (scenario.facility.world_id, run_id, branch_id)
        run_snapshots = snapshots_by_context.get(context, [])
        if any(
            snapshot["world_id"] != scenario.facility.world_id
            or snapshot["simulation_run_id"] != run_id
            or snapshot["branch_id"] != branch_id
            for snapshot in run_snapshots
        ):
            raise ScenarioLibraryError("Core snapshot context mismatch")
        run_records: list[dict[str, Any]] = []
        for event_index, source_record in enumerate(
            record for record in source["records"] if int(record["seed"]) == seed
        ):
            event = cast(dict[str, Any], source_record["event"])
            attributes = cast(dict[str, str], event.get("attributes", {}))
            refs: dict[str, Any] = {
                "binding_status": "UNBOUND",
                "core_snapshot_digest": None,
                "product_family": None,
                "lot": None,
                "route": None,
                "operation": None,
                "resource": None,
                "serialized_component": None,
            }
            lot_id = attributes.get("lot_id")
            exported_event = event
            if event.get("kind") == "LOT_RELEASED" and lot_id in configured_due_at:
                exported_event = {
                    **event,
                    "attributes": {
                        **attributes,
                        "due_at": configured_due_at[lot_id],
                        "due_at_source": M2_TARDINESS_DUE_AT_SOURCE,
                    },
                }
            matches = [
                (candidate, lot)
                for candidate in run_snapshots
                for lot in cast(list[dict[str, Any]], candidate["lots"])
                if lot.get("id") == lot_id
            ]
            if len(matches) > 1:
                raise ScenarioLibraryError(
                    "ambiguous Core lot identity across snapshots"
                )
            if matches:
                snapshot, lot = matches[0]
                refs["core_snapshot_digest"] = snapshot["core_snapshot_digest"]
                refs["lot"] = _ref(lot)
                family = snapshot["product_family"]
                if isinstance(family, Mapping):
                    refs["product_family"] = _ref(family)
                refs["route"] = _ref(cast(Mapping[str, Any], snapshot["route"]))
                route = cast(dict[str, Any], snapshot["route"])
                visits = cast(list[dict[str, Any]], route.get("visits", []))
                route_step = attributes.get("route_step")
                visit = next(
                    (item for item in visits if item.get("id") == route_step), None
                )
                if visit is not None:
                    refs["operation"] = _ref(visit)
                machine_id = attributes.get("machine_id")
                equipment = cast(list[dict[str, Any]], snapshot["equipment"])
                resource = next(
                    (item for item in equipment if item.get("id") == machine_id), None
                )
                if resource is not None:
                    refs["resource"] = _ref(resource)
                component_id = attributes.get("serialized_component_id")
                components = cast(list[dict[str, Any]], snapshot["components"])
                component = next(
                    (
                        item
                        for item in components
                        if item.get("id") == component_id
                        and item.get("lot_id") == lot_id
                    ),
                    None,
                )
                if component is not None:
                    refs["serialized_component"] = _ref(component)
                if (
                    refs["product_family"] is not None
                    and refs["route"] is not None
                    and refs["operation"] is not None
                    and refs["resource"] is not None
                    and refs["serialized_component"] is not None
                    and visit is not None
                    and resource is not None
                    and visit.get("equipment_id") == resource.get("id")
                ):
                    refs["binding_status"] = "BOUND"
            run_records.append(
                {
                    **source_record,
                    "event": exported_event,
                    "scenario_config_sha256": wire_revision,
                    "world_id": scenario.facility.world_id,
                    "branch_id": branch_id,
                    "simulation_run_id": run_id,
                    "scenario_revision_sha256": wire_revision,
                    "event_index": event_index,
                    "simulation_time": {
                        "tick": int(event["time"]),
                        "unit": scenario.time_unit.value,
                    },
                    "core_snapshot_digest": refs["core_snapshot_digest"],
                    "canonical_references": refs,
                }
            )
        run_bytes = b"".join(canonical_bytes(record) + b"\n" for record in run_records)
        records.extend(run_records)
        runs.append(
            {
                **identity,
                "simulation_run_id": run_id,
                "simulation_time": {
                    "start_tick": 0,
                    "horizon_tick": scenario.horizon,
                    "unit": scenario.time_unit.value,
                },
                "event_count": len(run_records),
                "event_history_sha256": hashlib.sha256(run_bytes).hexdigest(),
                "event_sequence_digest": source_run["event_sequence_digest"],
                "final_state_digest": source_run["final_state_digest"],
                "core_snapshot_digests": sorted(
                    {
                        record["core_snapshot_digest"]
                        for record in run_records
                        if record["core_snapshot_digest"] is not None
                    }
                ),
                "canonical_binding_status": (
                    "BOUND" if _run_canonically_bound(run_records) else "UNBOUND"
                ),
            }
        )
    event_bytes = b"".join(canonical_bytes(record) + b"\n" for record in records)
    return {
        "schema_version": "simulator.operational-history-export.v3",
        "provenance_class": "SYNTHETIC",
        "oracle_data_included": False,
        "scenario": wire_scenario,
        "seed_set": source["seed_set"],
        "event_history_sha256": hashlib.sha256(event_bytes).hexdigest(),
        "core_binding_status": "BOUND"
        if runs and all(run["canonical_binding_status"] == "BOUND" for run in runs)
        else "UNBOUND",
        "runs": runs,
        "records": records,
    }
