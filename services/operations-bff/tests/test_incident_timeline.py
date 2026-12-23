"""Authenticated Automation history client boundary tests."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from operations_bff.errors import PermissionDenied
from operations_bff.incident_timeline import (
    AUTOMATION_HISTORY_AUDIENCE,
    AUTOMATION_HISTORY_CONTRACT,
    AUTOMATION_HISTORY_PROJECTION,
    AUTOMATION_HISTORY_SCOPE,
    CORRELATION_HEADER,
    AutomationHistoryHTTPClient,
    IncidentTimelineQuery,
    IncidentTimelineService,
)


class Credentials:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []

    def access_token(self, *, audience: str, scope: str) -> str:
        self.requests.append((audience, scope))
        return "synthetic-automation-reader-token"


def test_timeline_client_sends_exact_authenticated_correlated_query() -> None:
    credentials = Credentials()
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "contract_version": AUTOMATION_HISTORY_CONTRACT,
                "projection_authority": AUTOMATION_HISTORY_PROJECTION,
                "world_id": "WORLD-1",
                "items": [],
            },
        )

    reader = AutomationHistoryHTTPClient(
        base_url="http://automation:8080/",
        credentials=credentials,
        http_client=httpx.Client(transport=httpx.MockTransport(respond)),
    )
    result = IncidentTimelineService(reader).get(
        IncidentTimelineQuery(
            world_id="WORLD-1",
            correlation_id="CORRELATION-1",
            request_correlation_id="REQUEST-1",
        ),
        generated_at=datetime(2026, 12, 22, tzinfo=UTC),
    )

    assert credentials.requests == [
        (AUTOMATION_HISTORY_AUDIENCE, AUTOMATION_HISTORY_SCOPE)
    ]
    assert result["events"] == []
    assert len(seen) == 1
    request = seen[0]
    assert request.url.path == "/internal/v1/workflows/history"
    assert request.url.params["world_id"] == "WORLD-1"
    assert request.url.params["correlation_id"] == "CORRELATION-1"
    assert request.headers["Authorization"] == (
        "Bearer synthetic-automation-reader-token"
    )
    assert request.headers[CORRELATION_HEADER] == "REQUEST-1"
    assert request.headers["Cache-Control"] == "no-store"


def test_timeline_client_propagates_authorization_denial() -> None:
    reader = AutomationHistoryHTTPClient(
        base_url="http://automation:8080",
        credentials=Credentials(),
        http_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(403, request=request)
            )
        ),
    )

    with pytest.raises(PermissionDenied):
        reader.read(
            IncidentTimelineQuery(
                world_id="WORLD-1",
                correlation_id="CORRELATION-1",
                request_correlation_id="REQUEST-1",
            )
        )
