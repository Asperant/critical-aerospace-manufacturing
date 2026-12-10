"""Strict readers for the two published wire shapes the validator judges.

This is the validator's own parsing of ``core.scheduling-snapshot.v1`` and
``scheduler.recovery-plan.v1``. It shares nothing with the planner's types: a field the
validator relies on is read here, from the wire, or the input is rejected. Nothing is
trimmed, case-folded, coerced or defaulted; any absent, mistyped or unknown value raises
``Malformed`` carrying a JSON-pointer-like path and never the value itself.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

SNAPSHOT_CONTRACT = "core.scheduling-snapshot.v1"
PLAN_CONTRACT = "scheduler.recovery-plan.v1"
FRESHNESS = ("FRESH", "DEGRADED", "STALE")
_TOKEN = re.compile(r"\S+")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_SNAPSHOT_KEYS = {
    "contract_version",
    "world_id",
    "snapshot_revision",
    "generated_at",
    "freshness",
    "lots",
    "equipment",
    "current_schedule_version",
}
_LOT_KEYS = {
    "id",
    "revision",
    "route_position",
    "priority",
    "due_at",
    "eligible_equipment_ids",
}
_POSITION_KEYS = {"route_id", "visit_id", "position", "operation_class_id"}
_PLAN_KEYS = {
    "contract_version",
    "recovery_plan_id",
    "incident_id",
    "world_id",
    "source_snapshot",
    "base_schedule_version",
    "generated_at",
    "valid_until",
    "generation",
    "affected_material",
    "affected_equipment",
    "assumptions",
    "objective_profile",
    "candidate_schedules",
    "recommended_candidate_id",
    "comparison",
    "rationale",
    "content_digest",
}
_CANDIDATE_KEYS = {
    "candidate_id",
    "algorithm",
    "horizon",
    "assignments",
    "solve",
    "predicted_objectives",
    "stability",
    "counterfactual",
    "validation_result",
}
MAINTENANCE = ("AVAILABLE", "PLANNED_MAINTENANCE", "IN_MAINTENANCE", "UNAVAILABLE")


class Malformed(ValueError):
    """An input field is absent, mistyped or unknown; the message is a path only."""


@dataclass(frozen=True)
class Lot:
    lot_id: str
    revision: str
    route_id: str
    visit_id: str
    eligible_equipment_ids: frozenset[str]


@dataclass(frozen=True)
class Equipment:
    equipment_id: str
    revision: str
    maintenance_state: str


@dataclass(frozen=True)
class Snapshot:
    world_id: str
    revision: str
    generated_at: datetime
    freshness_status: str
    valid_until: datetime
    schedule_version: str | None
    lots: Mapping[str, Lot]
    equipment: Mapping[str, Equipment]


@dataclass(frozen=True)
class Assignment:
    assignment_id: str
    lot_id: str
    lot_revision: str
    route_id: str
    visit_id: str
    equipment_id: str
    equipment_revision: str
    start_at: datetime
    end_at: datetime
    batch_id: str | None


@dataclass(frozen=True)
class Candidate:
    candidate_id: str
    horizon_start: datetime
    horizon_end: datetime
    assignments: tuple[Assignment, ...]


@dataclass(frozen=True)
class Plan:
    plan_id: str
    world_id: str
    snapshot_revision: str
    snapshot_generated_at: datetime
    base_schedule_version: str | None
    generated_at: datetime
    valid_until: datetime
    generator_id: str
    recommended_candidate_id: str
    content_digest: str
    candidates: tuple[Candidate, ...]


def text(value: object, path: str) -> str:
    if not isinstance(value, str) or _TOKEN.fullmatch(value) is None:
        raise Malformed(path)
    return value


def instant(value: object, path: str) -> datetime:
    parsed = text(value, path)
    try:
        moment = datetime.fromisoformat(parsed)
    except ValueError:
        raise Malformed(path) from None
    if moment.utcoffset() != timedelta(0):
        raise Malformed(path)
    return moment.astimezone(UTC)


def _mapping(
    value: object, path: str, keys: set[str] | None = None
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise Malformed(path)
    found = {key for key in value if isinstance(key, str)}
    if len(found) != len(value):
        raise Malformed(path)
    missing_or_extra = (keys - found) | (found - keys) if keys is not None else set()
    if missing_or_extra:
        raise Malformed(path)
    return value


def _list(value: object, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise Malformed(path)
    return list(cast("list[Any]", value))


def _choice(value: object, path: str, allowed: tuple[str, ...]) -> str:
    chosen = text(value, path)
    if chosen not in allowed:
        raise Malformed(path)
    return chosen


def read_snapshot(raw: object) -> Snapshot:
    top = _mapping(raw, "/", _SNAPSHOT_KEYS)
    if top["contract_version"] != SNAPSHOT_CONTRACT:
        raise Malformed("/contract_version")
    freshness = _mapping(top["freshness"], "/freshness", {"status", "valid_until"})
    lots: dict[str, Lot] = {}
    for index, item in enumerate(_list(top["lots"], "/lots")):
        path = f"/lots/{index}"
        lot = _mapping(item, path, _LOT_KEYS)
        position = _mapping(
            lot["route_position"], f"{path}/route_position", _POSITION_KEYS
        )
        eligible = [
            text(entry, f"{path}/eligible_equipment_ids/{n}")
            for n, entry in enumerate(
                _list(lot["eligible_equipment_ids"], f"{path}/eligible_equipment_ids")
            )
        ]
        lot_id = text(lot["id"], f"{path}/id")
        if lot_id in lots:
            raise Malformed(f"{path}/id")
        lots[lot_id] = Lot(
            lot_id,
            text(lot["revision"], f"{path}/revision"),
            text(position["route_id"], f"{path}/route_position/route_id"),
            text(position["visit_id"], f"{path}/route_position/visit_id"),
            frozenset(eligible),
        )
    equipment: dict[str, Equipment] = {}
    for index, item in enumerate(_list(top["equipment"], "/equipment")):
        path = f"/equipment/{index}"
        unit = _mapping(item, path, {"id", "revision", "maintenance_state"})
        unit_id = text(unit["id"], f"{path}/id")
        if unit_id in equipment:
            raise Malformed(f"{path}/id")
        equipment[unit_id] = Equipment(
            unit_id,
            text(unit["revision"], f"{path}/revision"),
            _choice(
                unit["maintenance_state"], f"{path}/maintenance_state", MAINTENANCE
            ),
        )
    version = top["current_schedule_version"]
    return Snapshot(
        text(top["world_id"], "/world_id"),
        text(top["snapshot_revision"], "/snapshot_revision"),
        instant(top["generated_at"], "/generated_at"),
        _choice(freshness["status"], "/freshness/status", FRESHNESS),
        instant(freshness["valid_until"], "/freshness/valid_until"),
        None if version is None else text(version, "/current_schedule_version"),
        lots,
        equipment,
    )


_ASSIGNMENT_KEYS = {
    "assignment_id",
    "lot_id",
    "lot_revision",
    "route_id",
    "visit_id",
    "equipment_id",
    "equipment_revision",
    "start_at",
    "end_at",
    "batch_id",
}


def _assignment(raw: object, path: str) -> Assignment:
    item = _mapping(raw, path, _ASSIGNMENT_KEYS)
    batch = item["batch_id"]
    return Assignment(
        text(item["assignment_id"], f"{path}/assignment_id"),
        text(item["lot_id"], f"{path}/lot_id"),
        text(item["lot_revision"], f"{path}/lot_revision"),
        text(item["route_id"], f"{path}/route_id"),
        text(item["visit_id"], f"{path}/visit_id"),
        text(item["equipment_id"], f"{path}/equipment_id"),
        text(item["equipment_revision"], f"{path}/equipment_revision"),
        instant(item["start_at"], f"{path}/start_at"),
        instant(item["end_at"], f"{path}/end_at"),
        None if batch is None else text(batch, f"{path}/batch_id"),
    )


def read_plan(raw: object) -> Plan:
    top = _mapping(raw, "/", _PLAN_KEYS)
    if top["contract_version"] != PLAN_CONTRACT:
        raise Malformed("/contract_version")
    source = _mapping(
        top["source_snapshot"],
        "/source_snapshot",
        {"snapshot_revision", "generated_at"},
    )
    generation = _mapping(
        top["generation"], "/generation", {"kind", "generator_id", "generator_version"}
    )
    candidates: list[Candidate] = []
    for index, item in enumerate(
        _list(top["candidate_schedules"], "/candidate_schedules")
    ):
        path = f"/candidate_schedules/{index}"
        candidate = _mapping(item, path, _CANDIDATE_KEYS)
        horizon = _mapping(
            candidate["horizon"], f"{path}/horizon", {"start_at", "end_at"}
        )
        candidate_id = text(candidate["candidate_id"], f"{path}/candidate_id")
        if any(known.candidate_id == candidate_id for known in candidates):
            raise Malformed(f"{path}/candidate_id")
        candidates.append(
            Candidate(
                candidate_id,
                instant(horizon["start_at"], f"{path}/horizon/start_at"),
                instant(horizon["end_at"], f"{path}/horizon/end_at"),
                tuple(
                    _assignment(entry, f"{path}/assignments/{n}")
                    for n, entry in enumerate(
                        _list(candidate["assignments"], f"{path}/assignments")
                    )
                ),
            )
        )
    digest = text(top["content_digest"], "/content_digest")
    if _DIGEST.fullmatch(digest) is None:
        raise Malformed("/content_digest")
    return Plan(
        text(top["recovery_plan_id"], "/recovery_plan_id"),
        text(top["world_id"], "/world_id"),
        text(source["snapshot_revision"], "/source_snapshot/snapshot_revision"),
        instant(source["generated_at"], "/source_snapshot/generated_at"),
        None
        if top["base_schedule_version"] is None
        else text(top["base_schedule_version"], "/base_schedule_version"),
        instant(top["generated_at"], "/generated_at"),
        instant(top["valid_until"], "/valid_until"),
        text(generation["generator_id"], "/generation/generator_id"),
        text(top["recommended_candidate_id"], "/recommended_candidate_id"),
        digest,
        tuple(candidates),
    )
