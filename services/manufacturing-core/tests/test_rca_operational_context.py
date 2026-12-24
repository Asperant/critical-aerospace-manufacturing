"""Focused contract and fail-closed checks for the WP-CORE-004 read adapter."""

from contextlib import nullcontext
from typing import cast

import psycopg
import pytest
from manufacturing_core.rca_operational_context import (
    RCA_OPERATIONAL_CONTEXT_PERMISSION,
    RcaOperationalContextRequestV1,
    RcaOperationalContextStatus,
    query_rca_operational_context_v1,
)
from psycopg.rows import DictRow
from pydantic import ValidationError


class _Connection:
    def __init__(self, source: dict[str, str] | None, rows: list[dict[str, object]]):
        self.source = source
        self.rows = rows
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def transaction(self):
        return nullcontext()

    def execute(self, query: str, params: tuple[object, ...]):
        self.calls.append((query, params))
        value = self.source if "FROM core.quality_excursion WHERE" in query else None
        if "FROM core.quality_excursion_component AS q" in query:
            value = self.rows

        class _Cursor:
            def fetchone(self):
                return value

            def fetchall(self):
                return value

        return _Cursor()


def request(**updates: str) -> RcaOperationalContextRequestV1:
    value = {
        "contract_version": "core.rca-operational-context.v1",
        "incident_id": "INC-1",
        "world_id": "world-1",
        "simulation_run_id": "run-1",
        "branch_id": "branch-1",
        "base_revision": "core-r1",
    }
    value.update(updates)
    return RcaOperationalContextRequestV1.model_validate(value)


def source(**updates: str) -> dict[str, str]:
    value = {
        "incident_id": "INC-1",
        "producer_id": "quality-decision-service",
        "source_event_id": "QE-1",
        "source_revision": "quality-r4",
        "world_id": "world-1",
        "simulation_run_id": "run-1",
        "branch_id": "branch-1",
        "base_revision": "core-r1",
    }
    value.update(updates)
    return value


def association(**updates: object) -> dict[str, object]:
    value: dict[str, object] = {
        "position": 0,
        "component_id": "COMP-1",
        "component_revision": "c-r1",
        "current_component_revision": "c-r1",
        "lot_id": "LOT-1",
        "lot_revision": "l-r1",
        "current_lot_revision": "l-r1",
        "order_id": "ORDER-1",
        "order_revision": "o-r1",
        "current_order_revision": "o-r1",
    }
    value.update(updates)
    return value


def _query(
    conn: _Connection,
    query_request: RcaOperationalContextRequestV1,
    *,
    trusted_permissions: frozenset[str],
):
    return query_rca_operational_context_v1(
        cast(psycopg.Connection[DictRow], conn),
        query_request,
        trusted_permissions=trusted_permissions,
    )


def test_request_is_exact_and_rejects_client_selected_targets() -> None:
    with pytest.raises(ValidationError):
        request(order_id="ORDER-CLIENT")


def test_query_requires_exact_trusted_permission() -> None:
    conn = _Connection(source(), [association()])
    with pytest.raises(PermissionError):
        _query(conn, request(), trusted_permissions=frozenset())
    assert conn.calls == []


def test_query_returns_exact_source_and_persisted_core_associations() -> None:
    conn = _Connection(source(), [association()])
    result = _query(
        conn,
        request(),
        trusted_permissions=frozenset({RCA_OPERATIONAL_CONTEXT_PERMISSION}),
    )
    assert result.status is RcaOperationalContextStatus.FOUND
    assert result.source_event_id == "QE-1"
    assert (result.associations[0].component_id, result.associations[0].lot_id) == (
        "COMP-1",
        "LOT-1",
    )
    assert "core.quality_excursion_component" in conn.calls[1][0]


@pytest.mark.parametrize(
    ("request_changes", "source_changes", "expected"),
    [
        ({"world_id": "world-other"}, {}, RcaOperationalContextStatus.CONTEXT_MISMATCH),
        ({"base_revision": "core-old"}, {}, RcaOperationalContextStatus.STALE),
        ({}, {"world_id": "world-other"}, RcaOperationalContextStatus.CONTEXT_MISMATCH),
    ],
)
def test_query_rejects_context_and_revision_drift(
    request_changes: dict[str, str],
    source_changes: dict[str, str],
    expected: RcaOperationalContextStatus,
) -> None:
    conn = _Connection(source(**source_changes), [association()])
    result = _query(
        conn,
        request(**request_changes),
        trusted_permissions=frozenset({RCA_OPERATIONAL_CONTEXT_PERMISSION}),
    )
    assert result.status is expected
    assert not result.associations


def test_query_marks_current_core_revision_drift_stale() -> None:
    conn = _Connection(source(), [association(current_lot_revision="l-r2")])
    result = _query(
        conn,
        request(),
        trusted_permissions=frozenset({RCA_OPERATIONAL_CONTEXT_PERMISSION}),
    )
    assert result.status is RcaOperationalContextStatus.STALE
    assert result.associations[0].lot_revision == "l-r1"
    assert result.associations[0].current_lot_revision == "l-r2"


def test_missing_source_and_incomplete_persisted_associations_are_explicit() -> None:
    permission = frozenset({RCA_OPERATIONAL_CONTEXT_PERMISSION})
    missing = _query(_Connection(None, []), request(), trusted_permissions=permission)
    assert missing.status is RcaOperationalContextStatus.NOT_FOUND
    incomplete = _query(
        _Connection(source(), []), request(), trusted_permissions=permission
    )
    assert incomplete.status is RcaOperationalContextStatus.AMBIGUOUS
