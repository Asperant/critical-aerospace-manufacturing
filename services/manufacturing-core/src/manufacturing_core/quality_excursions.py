"""Core-owned persistence boundary for confirmed quality excursions.

Core accepts an already-confirmed quality decision from an authenticated
producer. It does not detect excursions or infer their affected components.
Only serialized component IDs supplied with the confirmed event are accepted;
Core validates those identities and derives lot/order associations from its own
canonical rows in the same transaction.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, Self

import psycopg
from psycopg.rows import DictRow
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from manufacturing_core.authz import Decision, evaluate_core_command

_Identity = Annotated[str, StringConstraints(strict=True, pattern=r"^\S+$")]
QUALITY_EXCURSION_OPERATION = "core.quality-excursion"
QUALITY_EXCURSION_OPERATION_VERSION = 1


class QualityExcursionRejection(StrEnum):
    UNAUTHORIZED_PRODUCER = "UNAUTHORIZED_PRODUCER"
    OPERATION_VERSION_MISMATCH = "OPERATION_VERSION_MISMATCH"
    SOURCE_CONFLICT = "SOURCE_CONFLICT"
    COMPONENT_NOT_FOUND = "COMPONENT_NOT_FOUND"
    COMPONENT_REVISION_STALE = "COMPONENT_REVISION_STALE"


class QualityExcursionRejected(ValueError):
    """Stable rejection code; messages never include request values."""

    def __init__(self, code: QualityExcursionRejection) -> None:
        self.code = code
        super().__init__(code.value)


class QualityExcursionComponentRefV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    component_id: _Identity
    expected_revision: _Identity


class QualityExcursionProducerEventV1(BaseModel):
    """Exact immutable quality-decision input from the authorized producer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["core.quality-excursion.v1"]
    incident_id: _Identity
    source_event_id: _Identity
    source_revision: _Identity
    idempotency_key: _Identity
    world_id: _Identity
    simulation_run_id: _Identity
    branch_id: _Identity
    base_revision: _Identity
    affected_components: Annotated[
        tuple[QualityExcursionComponentRefV1, ...], Field(min_length=1)
    ]

    @model_validator(mode="after")
    def unique_components(self) -> Self:
        ids = tuple(item.component_id for item in self.affected_components)
        if len(ids) != len(set(ids)):
            raise ValueError("affected component identities must be unique")
        return self


class TrustedQualityExcursionProducer(BaseModel):
    """Server-derived principal supplied by the Core authentication boundary.

    This value is not built from the quality event's wire payload. The Core
    service must receive it from authenticated middleware or an equivalent
    trusted transport adapter.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    producer_id: _Identity
    permissions: frozenset[_Identity]


class QualityExcursionComponentBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    position: Annotated[int, Field(strict=True, ge=0)]
    component_id: _Identity
    component_revision: _Identity
    lot_id: _Identity
    lot_revision: _Identity
    order_id: _Identity
    order_revision: _Identity


class QualityExcursionRecordV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["core.quality-excursion.v1"]
    incident_id: _Identity
    producer_id: _Identity
    source_event_id: _Identity
    source_revision: _Identity
    idempotency_key: _Identity
    world_id: _Identity
    simulation_run_id: _Identity
    branch_id: _Identity
    base_revision: _Identity
    source_digest: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    recorded_at: datetime
    affected_components: Annotated[
        tuple[QualityExcursionComponentBinding, ...], Field(min_length=1)
    ]


@dataclass(frozen=True)
class QualityExcursionWriteResult:
    record: QualityExcursionRecordV1
    idempotent_replay: bool


@dataclass(frozen=True)
class BoundQualityExcursionProducerCommandV1:
    event: QualityExcursionProducerEventV1
    producer: TrustedQualityExcursionProducer


def bind_quality_excursion_producer_command_v1(
    *,
    operation_id: str,
    operation_version: int,
    event: QualityExcursionProducerEventV1,
    producer: TrustedQualityExcursionProducer,
) -> BoundQualityExcursionProducerCommandV1:
    """Bind the exact command version to already-authenticated server context."""
    if (
        operation_id != QUALITY_EXCURSION_OPERATION
        or type(operation_version) is not int
        or operation_version != QUALITY_EXCURSION_OPERATION_VERSION
        or event.contract_version != "core.quality-excursion.v1"
    ):
        raise QualityExcursionRejected(
            QualityExcursionRejection.OPERATION_VERSION_MISMATCH
        )
    if (
        evaluate_core_command(producer.permissions, "RecordQualityExcursion")
        is not Decision.ALLOW
    ):
        raise QualityExcursionRejected(QualityExcursionRejection.UNAUTHORIZED_PRODUCER)
    return BoundQualityExcursionProducerCommandV1(event=event, producer=producer)


def _source_digest(producer_id: str, event: QualityExcursionProducerEventV1) -> str:
    payload = {"producer_id": producer_id, "event": event.model_dump(mode="json")}
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _component_bindings(
    conn: psycopg.Connection[DictRow], event: QualityExcursionProducerEventV1
) -> tuple[QualityExcursionComponentBinding, ...]:
    ordered = tuple(sorted(event.affected_components, key=lambda ref: ref.component_id))
    rows = conn.execute(
        "SELECT c.id AS component_id, c.revision AS component_revision, "
        "c.lot_id, l.revision AS lot_revision, l.order_id, "
        "o.revision AS order_revision "
        "FROM core.serialized_component AS c "
        "JOIN core.lot AS l ON l.id = c.lot_id "
        "JOIN core.production_order AS o ON o.id = l.order_id "
        "WHERE c.id = ANY(%s) ORDER BY c.id FOR SHARE OF c, l, o",
        ([ref.component_id for ref in ordered],),
    ).fetchall()
    if len(rows) != len(ordered):
        raise QualityExcursionRejected(QualityExcursionRejection.COMPONENT_NOT_FOUND)
    bindings: list[QualityExcursionComponentBinding] = []
    for position, (expected, row) in enumerate(zip(ordered, rows, strict=True)):
        if row["component_id"] != expected.component_id:
            raise QualityExcursionRejected(
                QualityExcursionRejection.COMPONENT_NOT_FOUND
            )
        if row["component_revision"] != expected.expected_revision:
            raise QualityExcursionRejected(
                QualityExcursionRejection.COMPONENT_REVISION_STALE
            )
        bindings.append(QualityExcursionComponentBinding(position=position, **row))
    return tuple(bindings)


def _load_record(
    conn: psycopg.Connection[DictRow], row: Mapping[str, object]
) -> QualityExcursionRecordV1:
    links = conn.execute(
        "SELECT position, component_id, component_revision, lot_id, lot_revision, "
        "order_id, order_revision FROM core.quality_excursion_component "
        "WHERE incident_id = %s ORDER BY position",
        (row["incident_id"],),
    ).fetchall()
    values = dict(row)
    values["contract_version"] = "core.quality-excursion.v1"
    values["affected_components"] = tuple(links)
    return QualityExcursionRecordV1.model_validate(values)


def record_quality_excursion_v1(
    conn: psycopg.Connection[DictRow],
    event: QualityExcursionProducerEventV1,
    producer: TrustedQualityExcursionProducer,
) -> QualityExcursionWriteResult:
    """Atomically persist one confirmed event and Core-derived target bindings.

    Authorization is exact permission `core.quality-excursion.record`, applied
    to a server-derived producer. Replays with identical source bytes return the
    existing record; identity reuse with different content is rejected.
    """
    if (
        evaluate_core_command(producer.permissions, "RecordQualityExcursion")
        is not Decision.ALLOW
    ):
        raise QualityExcursionRejected(QualityExcursionRejection.UNAUTHORIZED_PRODUCER)

    digest = _source_digest(producer.producer_id, event)
    lock_keys = sorted(
        (
            f"core.quality-excursion:incident:{event.incident_id}",
            f"core.quality-excursion:source:{producer.producer_id}:{event.source_event_id}",
            f"core.quality-excursion:idempotency:{producer.producer_id}:{event.idempotency_key}",
        )
    )
    with conn.transaction():
        for key in lock_keys:
            conn.execute(
                "SELECT pg_catalog.pg_advisory_xact_lock("
                "pg_catalog.hashtextextended(%s, 0))",
                (key,),
            )
        existing = conn.execute(
            "SELECT * FROM core.quality_excursion WHERE incident_id = %s "
            "OR (producer_id = %s AND source_event_id = %s) "
            "OR (producer_id = %s AND idempotency_key = %s) FOR UPDATE",
            (
                event.incident_id,
                producer.producer_id,
                event.source_event_id,
                producer.producer_id,
                event.idempotency_key,
            ),
        ).fetchall()
        if existing:
            if len(existing) != 1 or existing[0]["source_digest"] != digest:
                raise QualityExcursionRejected(
                    QualityExcursionRejection.SOURCE_CONFLICT
                )
            return QualityExcursionWriteResult(
                record=_load_record(conn, existing[0]), idempotent_replay=True
            )

        bindings = _component_bindings(conn, event)
        row = conn.execute(
            "INSERT INTO core.quality_excursion "
            "(incident_id, producer_id, source_event_id, source_revision, "
            "idempotency_key, world_id, simulation_run_id, branch_id, "
            "base_revision, source_digest) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "RETURNING incident_id, producer_id, source_event_id, source_revision, "
            "idempotency_key, world_id, simulation_run_id, branch_id, "
            "base_revision, source_digest, recorded_at",
            (
                event.incident_id,
                producer.producer_id,
                event.source_event_id,
                event.source_revision,
                event.idempotency_key,
                event.world_id,
                event.simulation_run_id,
                event.branch_id,
                event.base_revision,
                digest,
            ),
        ).fetchone()
        assert row is not None
        for binding in bindings:
            conn.execute(
                "INSERT INTO core.quality_excursion_component "
                "(incident_id, position, component_id, component_revision, "
                "lot_id, lot_revision, order_id, order_revision) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    event.incident_id,
                    binding.position,
                    binding.component_id,
                    binding.component_revision,
                    binding.lot_id,
                    binding.lot_revision,
                    binding.order_id,
                    binding.order_revision,
                ),
            )
        return QualityExcursionWriteResult(
            record=_load_record(conn, row), idempotent_replay=False
        )
