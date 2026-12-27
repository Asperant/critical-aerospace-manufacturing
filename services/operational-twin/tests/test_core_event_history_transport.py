from __future__ import annotations

import httpx
import pytest
from operational_twin.core_event_history_http import (
    CORE_EVENT_HISTORY_SCOPE,
    CoreEventHistoryHttpSource,
    EventHistorySourceError,
)

STAMP_1 = "2026-12-22T12:00:01Z"
STAMP_2 = "2026-12-22T12:00:02Z"


class _Credentials:
    def __init__(self):
        self.requests = []

    def access_token(self, *, audience: str, scope: str) -> str:
        self.requests.append((audience, scope))
        return "signed-twin-token"


def _page(records, *, has_more=False, boundary=None, cursor=None):
    result = {
        "contract_version": "core.event-history.v1",
        "world_id": "world-a",
        "simulation_run_id": "run-a",
        "branch_id": "branch-a",
        "records": records,
        "has_more": has_more,
        "replay_boundary": boundary,
    }
    if cursor is not None:
        result["next_cursor"] = cursor
    return result


def _record(index, stamp):
    return {
        "outbox_id": f"outbox-{index}",
        "created_at": stamp,
        "event": {
            "event_id": f"event-{index}",
            "event_type": "production.lot-held",
            "world_id": "world-a",
            "producer": "manufacturing-core",
            "correlation_id": "corr-a",
            "trace_id": "trace-a",
            "payload": {
                "aggregate_type": "Lot",
                "aggregate_id": "lot-a",
                "aggregate_version": index,
            },
        },
    }


def _source(handler, credentials=None):
    client = httpx.Client(
        base_url="https://core.internal",
        transport=httpx.MockTransport(handler),
    )
    auth = credentials or _Credentials()
    return (
        CoreEventHistoryHttpSource(
            client=client,
            credentials=auth,
            core_audience="manufacturing-core",
        ),
        client,
        auth,
    )


def test_pages_keep_exact_scope_and_fixed_replay_boundary():
    boundary = {"created_at": STAMP_2, "outbox_id": "outbox-2"}
    cursor = {
        "world_id": "world-a",
        "simulation_run_id": "run-a",
        "branch_id": "branch-a",
        "after": {"created_at": STAMP_1, "outbox_id": "outbox-1"},
        "replay_boundary": boundary,
    }
    pages = [
        _page([_record(1, STAMP_1)], has_more=True, boundary=boundary, cursor=cursor),
        _page([_record(2, STAMP_2)], boundary=boundary),
    ]
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=pages.pop(0))

    source, client, credentials = _source(handler)
    try:
        results = list(
            source.pages(
                world_id="world-a",
                simulation_run_id="run-a",
                branch_id="branch-a",
                limit=1,
            )
        )
        assert len(results) == 2
        assert results[0]["records"][0]["event"]["event_id"] == "event-1"
        assert results[1]["replay_boundary"] == boundary
        assert requests[0].headers["authorization"] == "Bearer signed-twin-token"
        assert requests[0].url.path == (
            "/internal/v1/worlds/world-a/event-history/query"
        )
        assert requests[1].read()
        assert credentials.requests == [
            ("manufacturing-core", CORE_EVENT_HISTORY_SCOPE),
            ("manufacturing-core", CORE_EVENT_HISTORY_SCOPE),
        ]
    finally:
        client.close()


def test_partial_replay_sends_only_the_exact_checkpoint_id():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=_page([]))

    source, client, _ = _source(handler)
    try:
        page = source.read_page(
            world_id="world-a",
            simulation_run_id="run-a",
            branch_id="branch-a",
            after_event_id="event-7",
        )
        assert page["records"] == []
        assert requests[0].read()
        assert b'"after_event_id":"event-7"' in requests[0].content
    finally:
        client.close()


def test_wrong_scope_and_cross_branch_event_are_rejected():
    response = _page(
        [
            {
                **_record(1, STAMP_1),
                "event": {
                    **_record(1, STAMP_1)["event"],
                    "branch_id": "branch-b",
                },
            }
        ]
    )
    source, client, _ = _source(lambda _request: httpx.Response(200, json=response))
    try:
        with pytest.raises(EventHistorySourceError, match="BRANCH_MISMATCH"):
            source.read_page(
                world_id="world-a",
                simulation_run_id="run-a",
                branch_id="branch-a",
            )
        with pytest.raises(EventHistorySourceError, match="CURSOR_SCOPE_MISMATCH"):
            source.read_page(
                world_id="world-a",
                simulation_run_id="run-a",
                branch_id="branch-a",
                cursor={
                    "world_id": "world-b",
                    "simulation_run_id": "run-a",
                    "branch_id": "branch-a",
                },
            )
    finally:
        client.close()


def test_stale_or_out_of_order_page_is_rejected():
    source, client, _ = _source(
        lambda _request: httpx.Response(
            200,
            json=_page(
                [_record(2, STAMP_2), _record(1, STAMP_1)],
                boundary={"created_at": STAMP_2, "outbox_id": "outbox-2"},
            ),
        )
    )
    try:
        with pytest.raises(EventHistorySourceError, match="ORDER_INVALID"):
            source.read_page(
                world_id="world-a", simulation_run_id="run-a", branch_id="branch-a"
            )
    finally:
        client.close()


def test_private_http_requires_explicit_demo_allowance():
    client = httpx.Client(base_url="http://demo-core:8080")
    try:
        with pytest.raises(EventHistorySourceError, match="TRANSPORT_REJECTED"):
            CoreEventHistoryHttpSource(
                client=client,
                credentials=_Credentials(),
                core_audience="manufacturing-core",
            )
        assert CoreEventHistoryHttpSource(
            client=client,
            credentials=_Credentials(),
            core_audience="manufacturing-core",
            allow_private_internal_http=True,
        )
    finally:
        client.close()
