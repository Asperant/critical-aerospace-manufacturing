"""Exact, read-only Core association lookup for RCA invocation v2.

The query returns only associations persisted with an accepted Core
QualityExcursion. It never derives targets from event history or incident text.
Authorization is supplied by the authenticated Core transport boundary.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Literal

import psycopg
from psycopg.rows import DictRow
from pydantic import BaseModel, ConfigDict, StringConstraints

_Identity = Annotated[str, StringConstraints(strict=True, pattern=r"^\S+$")]
RCA_OPERATIONAL_CONTEXT_PERMISSION = "core.rca-operational-context.read"


class RcaOperationalContextStatus(StrEnum):
    FOUND = "FOUND"
    NOT_FOUND = "NOT_FOUND"
    AMBIGUOUS = "AMBIGUOUS"
    STALE = "STALE"
    CONTEXT_MISMATCH = "CONTEXT_MISMATCH"


class RcaOperationalContextRequestV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["core.rca-operational-context.v1"]
    incident_id: _Identity
    world_id: _Identity
    simulation_run_id: _Identity
    branch_id: _Identity
    base_revision: _Identity


class RcaOperationalAssociationV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    position: int
    component_id: _Identity
    component_revision: _Identity
    current_component_revision: _Identity
    lot_id: _Identity
    lot_revision: _Identity
    current_lot_revision: _Identity
    order_id: _Identity
    order_revision: _Identity
    current_order_revision: _Identity


class RcaOperationalContextResultV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["core.rca-operational-context.v1"]
    status: RcaOperationalContextStatus
    incident_id: _Identity
    producer_id: _Identity | None = None
    source_event_id: _Identity | None = None
    source_revision: _Identity | None = None
    world_id: _Identity | None = None
    simulation_run_id: _Identity | None = None
    branch_id: _Identity | None = None
    base_revision: _Identity | None = None
    associations: tuple[RcaOperationalAssociationV1, ...] = ()


def _result(
    incident_id: str,
    status: RcaOperationalContextStatus,
    source: Mapping[str, object] | None = None,
    associations: tuple[RcaOperationalAssociationV1, ...] = (),
) -> RcaOperationalContextResultV1:
    values: dict[str, object] = {
        "contract_version": "core.rca-operational-context.v1",
        "status": status,
        "incident_id": incident_id,
        "associations": associations,
    }
    if source is not None:
        values.update(
            producer_id=source["producer_id"],
            source_event_id=source["source_event_id"],
            source_revision=source["source_revision"],
            world_id=source["world_id"],
            simulation_run_id=source["simulation_run_id"],
            branch_id=source["branch_id"],
            base_revision=source["base_revision"],
        )
    return RcaOperationalContextResultV1.model_validate(values)


def query_rca_operational_context_v1(
    conn: psycopg.Connection[DictRow],
    request: RcaOperationalContextRequestV1,
    *,
    trusted_permissions: frozenset[str],
) -> RcaOperationalContextResultV1:
    """Resolve exact persisted Core associations using a trusted read grant.

    The authenticated transport must provide `trusted_permissions`; request
    fields can never confer it. Revision drift in any linked Core entity is
    returned as STALE while retaining the captured and current revisions.
    """
    if RCA_OPERATIONAL_CONTEXT_PERMISSION not in trusted_permissions:
        raise PermissionError("Core operational-context read is not authorized")

    with conn.transaction():
        source = conn.execute(
            "SELECT incident_id, producer_id, source_event_id, source_revision, "
            "world_id, simulation_run_id, branch_id, base_revision "
            "FROM core.quality_excursion WHERE incident_id = %s",
            (request.incident_id,),
        ).fetchone()
        if source is None:
            return _result(request.incident_id, RcaOperationalContextStatus.NOT_FOUND)

        if (
            source["world_id"] != request.world_id
            or source["simulation_run_id"] != request.simulation_run_id
            or source["branch_id"] != request.branch_id
        ):
            return _result(
                request.incident_id,
                RcaOperationalContextStatus.CONTEXT_MISMATCH,
                source,
            )
        if source["base_revision"] != request.base_revision:
            return _result(
                request.incident_id, RcaOperationalContextStatus.STALE, source
            )

        rows = conn.execute(
            "SELECT q.position, q.component_id, q.component_revision, "
            "c.revision AS current_component_revision, q.lot_id, q.lot_revision, "
            "l.revision AS current_lot_revision, q.order_id, q.order_revision, "
            "o.revision AS current_order_revision "
            "FROM core.quality_excursion_component AS q "
            "JOIN core.serialized_component AS c ON c.id = q.component_id "
            "JOIN core.lot AS l ON l.id = q.lot_id "
            "JOIN core.production_order AS o ON o.id = q.order_id "
            "WHERE q.incident_id = %s ORDER BY q.position",
            (request.incident_id,),
        ).fetchall()
        associations = tuple(
            RcaOperationalAssociationV1.model_validate(row) for row in rows
        )
        if not associations:
            return _result(
                request.incident_id, RcaOperationalContextStatus.AMBIGUOUS, source
            )

        stale = any(
            item.component_revision != item.current_component_revision
            or item.lot_revision != item.current_lot_revision
            or item.order_revision != item.current_order_revision
            for item in associations
        )
        return _result(
            request.incident_id,
            RcaOperationalContextStatus.STALE
            if stale
            else RcaOperationalContextStatus.FOUND,
            source,
            associations,
        )
