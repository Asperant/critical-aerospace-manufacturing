from __future__ import annotations

from datetime import UTC, datetime

import pytest
from manufacturing_core.dispatch_policy_facts_v2 import (
    DispatchPolicyFactsRequestV2,
    DispatchPolicyFactsUnavailable,
    query_core_dispatch_policy_facts_v2,
)


class _Result:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _Connection:
    def __init__(self, rows):
        self.rows = list(rows)
        self.queries = []

    def execute(self, query, params=None):
        self.queries.append((query, params))
        if query.startswith("SET TRANSACTION"):
            return _Result(None)
        return _Result(self.rows.pop(0))


def _request(**changes):
    values = {
        "world_id": "world-1",
        "environment_id": "demo",
        "proposal_id": "proposal-1",
        "proposal_revision": "proposal-r4",
        "plan_id": "plan-1",
        "plan_digest": "sha256:" + "a" * 64,
        "lot_id": "lot-1",
    }
    values.update(changes)
    return DispatchPolicyFactsRequestV2(**values)


def _rows(**changes):
    lot = {
        "lot_revision": "lot-r5",
        "state_revision": "lot-r5",
        "lifecycle_state": "RELEASED",
        "execution_state": "QUEUED",
        "route_id": "route-1",
        "route_revision": "route-r2",
        "held": False,
    }
    active = {
        "world_id": "world-1",
        "schedule_id": "schedule-1",
        "proposal_id": "proposal-1",
        "schedule_revision": "schedule-r4",
        "run_id": "run-1",
        "branch_id": "PRIMARY",
        "source_revision": "source-r7",
        "policy_revision": "policy-r3",
        "status": "ACTIVE",
    }
    lot.update(changes.pop("lot", {}))
    active.update(changes.pop("active", {}))
    assert not changes
    return [lot, active]


def test_reads_only_core_owned_lot_and_active_schedule_facts():
    connection = _Connection(_rows())
    response = query_core_dispatch_policy_facts_v2(
        connection,
        _request(),
        deployment_environment_id="demo",
        now=datetime(2026, 12, 21, tzinfo=UTC),
    )
    assert response.contract_version == "core.dispatch-policy-facts.v2"
    assert response.facts.active_schedule_proposal_id == "proposal-1"
    assert response.facts.lot_revision == "lot-r5"
    assert response.query_binding.plan_id == "plan-1"
    assert "operation_id" not in type(response.facts).model_fields
    assert "operation_revision" not in type(response.facts).model_fields
    assert connection.queries[0][0].startswith(
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
    )
    assert connection.queries[1][1] == ("lot-1",)
    assert connection.queries[2][1] == ("world-1",)


@pytest.mark.parametrize(
    ("request_changes", "rows", "environment", "reason"),
    [
        (
            {},
            _rows(active={"proposal_id": "other-proposal"}),
            "demo",
            "ACTIVE_PROPOSAL_MISMATCH",
        ),
        (
            {},
            _rows(lot={"state_revision": "lot-r4"}),
            "demo",
            "LOT_REVISION_CONTRADICTION",
        ),
        ({}, [None, _rows()[1]], "demo", "LOT_FACTS_UNAVAILABLE"),
        ({}, _rows(), "different", "ENVIRONMENT_BINDING_MISMATCH"),
    ],
)
def test_missing_or_inconsistent_facts_fail_closed(
    request_changes, rows, environment, reason
):
    connection = _Connection(rows)
    with pytest.raises(DispatchPolicyFactsUnavailable, match=reason):
        query_core_dispatch_policy_facts_v2(
            connection,
            _request(**request_changes),
            deployment_environment_id=environment,
        )


def test_invalid_clock_fails_closed():
    with pytest.raises(DispatchPolicyFactsUnavailable, match="UTC_CLOCK_REQUIRED"):
        query_core_dispatch_policy_facts_v2(
            _Connection(_rows()),
            _request(),
            deployment_environment_id="demo",
            now=datetime(2026, 12, 21),
        )
