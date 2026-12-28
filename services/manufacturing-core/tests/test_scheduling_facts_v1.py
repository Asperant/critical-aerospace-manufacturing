from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from manufacturing_core.scheduling_facts_v1 import (
    SchedulingFactsError,
    SchedulingFactsQueryV1,
    SchedulingFactsRequestV1,
    validate_scheduling_facts_context,
)


class _Result:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _Connection:
    def __init__(self, rows):
        self.info = SimpleNamespace()
        self.rows = list(rows)
        self.queries = []

    def execute(self, query, params):
        self.queries.append((query, params))
        return _Result(self.rows.pop(0))


def _request(**overrides):
    fields = {
        "contract_version": "core.scheduling-facts.v1",
        "world_id": "world-1",
        "branch_id": "branch-1",
        "simulation_run_id": "run-1",
        "lot_visit_ids": {"lot-1": "visit-2"},
        "equipment_ids": ("machine-1",),
    }
    fields.update(overrides)
    return SchedulingFactsRequestV1(**fields)


def test_query_returns_core_revisions_and_owner_approved_visit_equipment_set():
    connection = _Connection(
        [
            {
                "lot_id": "lot-1",
                "lot_revision": "lot-r3",
                "order_id": "order-1",
                "order_revision": "order-r4",
                "priority": 70,
                "due_at": datetime(2027, 1, 3, tzinfo=UTC),
                "route_id": "route-1",
                "visit_id": "visit-2",
                "visit_revision": "visit-r2",
                "position": 1,
                "operation_class_id": "finish-cnc",
                "equipment_id": "machine-1",
            },
            {"id": "machine-1", "revision": "equipment-r8"},
        ]
    )
    result = SchedulingFactsQueryV1(connection).read(_request())
    assert result["contract_version"] == "core.scheduling-facts.v1"
    assert result["world_id"] == "world-1"
    assert result["lots"] == [
        {
            "id": "lot-1",
            "revision": "lot-r3",
            "route_position": {
                "route_id": "route-1",
                "visit_id": "visit-2",
                "position": 1,
                "operation_class_id": "finish-cnc",
            },
            "priority": 70,
            "due_at": "2027-01-03T00:00:00Z",
            "eligible_equipment_ids": ["machine-1"],
        }
    ]
    assert result["equipment"] == [{"id": "machine-1", "revision": "equipment-r8"}]
    assert connection.queries[0][1] == ("visit-2", "lot-1")


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (None, "LOT_ROUTE_VISIT_NOT_FOUND"),
        (
            {
                "lot_id": "lot-1",
                "lot_revision": "lot-r1",
                "priority": None,
                "due_at": None,
            },
            "ORDER_SCHEDULING_FACTS_INCOMPLETE",
        ),
    ],
)
def test_query_rejects_missing_lot_route_or_canonical_order_facts(row, expected):
    with pytest.raises(SchedulingFactsError, match=expected):
        SchedulingFactsQueryV1(_Connection([row])).read(_request())


def test_context_requires_exact_client_scope_operation_and_world():
    request = _request()
    args = {
        "operation_id": "getCoreSchedulingFactsV1",
        "operation_version": 1,
        "path_world_id": "world-1",
        "expected_world_id": "world-1",
        "service_identity": "cap-twin",
        "authorized_scopes": frozenset({"core:scheduling-facts:read"}),
    }
    validate_scheduling_facts_context(request, **args)
    for field, value, code in (
        ("service_identity", "cap-ai-intelligence", "AUTHENTICATED_SERVICE_REQUIRED"),
        (
            "authorized_scopes",
            frozenset({"core:scheduling-facts:read", "core:facility-state:read"}),
            "EXACT_READ_SCOPE_REQUIRED",
        ),
        ("path_world_id", "other-world", "WORLD_SCOPE_MISMATCH"),
        ("operation_id", "anotherOperation", "OPERATION_VERSION_MISMATCH"),
    ):
        rejected = dict(args)
        rejected[field] = value
        with pytest.raises(SchedulingFactsError, match=code):
            validate_scheduling_facts_context(request, **rejected)


def test_request_rejects_duplicate_or_unsorted_equipment_scope():
    with pytest.raises(ValueError):
        _request(equipment_ids=("machine-2", "machine-1"))
    with pytest.raises(ValueError):
        _request(equipment_ids=("machine-1", "machine-1"))
