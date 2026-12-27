from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from manufacturing_scheduler.twin_snapshot_http import (
    AUDIENCE,
    CLIENT_ID,
    ISSUER,
    READ_SCOPE,
    TOKEN_URL,
    SchedulerTwinCredentials,
    TwinSchedulingSnapshotHttpClient,
    TwinSnapshotReadError,
)

ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT = json.loads(
    (
        ROOT
        / "services/manufacturing-core/contracts/v1/scheduling-snapshot.normal.json"
    ).read_text(encoding="utf-8")
)
NOW = datetime(2026, 10, 27, 8, 1, tzinfo=UTC)


class _Credentials:
    def token(self) -> str:
        return "signed-service-token"


class _Response:
    def __init__(self, status_code: int, payload: object) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> object:
        return self._payload


def _environ(**overrides: str) -> dict[str, str]:
    values = {
        "CAP_SCHEDULER_TWIN_TOKEN_URL": TOKEN_URL,
        "CAP_SCHEDULER_TWIN_CLIENT_ID": CLIENT_ID,
        "CAP_SCHEDULER_TWIN_CLIENT_SCOPE": READ_SCOPE,
        "CAP_SCHEDULER_TWIN_CLIENT_SECRET": "test-secret-from-provider",
    }
    values.update(overrides)
    return values


def test_scheduler_credentials_are_pinned_to_exact_approved_grant() -> None:
    seen: dict[str, Any] = {}

    class Provider:
        def token(self) -> str:
            return "token"

    def factory(**kwargs: Any) -> Provider:
        seen.update(kwargs)
        return Provider()

    credentials = SchedulerTwinCredentials(_environ(), provider_factory=factory)

    assert credentials.token() == "token"
    assert seen["token_url"] == TOKEN_URL
    assert seen["client_id"] == CLIENT_ID
    assert seen["scopes"] == frozenset({READ_SCOPE})
    assert seen["secret_env"] == "CAP_SCHEDULER_TWIN_CLIENT_SECRET"
    assert AUDIENCE == "digital-twin-service"
    assert ISSUER == "http://keycloak:8080/realms/cap-platform"


@pytest.mark.parametrize(
    "change",
    [
        {"CAP_SCHEDULER_TWIN_TOKEN_URL": "https://wrong.example/token"},
        {"CAP_SCHEDULER_TWIN_CLIENT_ID": "cap-ai-intelligence"},
        {
            "CAP_SCHEDULER_TWIN_CLIENT_SCOPE": (
                "twin:scheduling-snapshot:read core:lot:dispatch"
            )
        },
        {"CAP_SCHEDULER_TWIN_CLIENT_SECRET": " "},
    ],
)
def test_scheduler_credentials_reject_non_exact_binding(change: dict[str, str]) -> None:
    with pytest.raises(TwinSnapshotReadError) as caught:
        SchedulerTwinCredentials(_environ(**change))
    assert caught.value.code == "SERVICE_IDENTITY_BINDING_INVALID"


def test_snapshot_read_uses_world_scoped_authenticated_route_and_strict_parser() -> (
    None
):
    seen: dict[str, Any] = {}

    def get(url: str, **kwargs: Any) -> _Response:
        seen.update(url=url, **kwargs)
        return _Response(200, SNAPSHOT)

    client = TwinSchedulingSnapshotHttpClient(
        base_url="http://digital-twin:8082",
        credentials=_Credentials(),
        get=get,
        clock=lambda: NOW,
    )

    result = client.read_snapshot("PRIMARY")

    assert result.world_id == "PRIMARY"
    assert result.snapshot_revision == "twin-rev-184202"
    assert (
        seen["url"]
        == "http://digital-twin:8082/internal/v1/scheduling-snapshots/PRIMARY"
    )
    assert seen["headers"]["Authorization"] == "Bearer signed-service-token"
    assert seen["headers"]["Cache-Control"] == "no-store"
    assert seen["timeout"] == 3.0


def test_snapshot_read_rejects_mismatched_world_stale_and_denied_results() -> None:
    changed = dict(SNAPSHOT, world_id="SECONDARY")
    client = TwinSchedulingSnapshotHttpClient(
        base_url="http://digital-twin:8082",
        credentials=_Credentials(),
        get=lambda *_args, **_kwargs: _Response(200, changed),
        clock=lambda: NOW,
    )
    with pytest.raises(TwinSnapshotReadError) as mismatch:
        client.read_snapshot("PRIMARY")
    assert mismatch.value.code == "TWIN_SNAPSHOT_INVALID_OR_STALE"

    stale = TwinSchedulingSnapshotHttpClient(
        base_url="http://digital-twin:8082",
        credentials=_Credentials(),
        get=lambda *_args, **_kwargs: _Response(200, SNAPSHOT),
        clock=lambda: datetime(2026, 10, 27, 8, 6, tzinfo=UTC),
    )
    with pytest.raises(TwinSnapshotReadError) as stale_error:
        stale.read_snapshot("PRIMARY")
    assert stale_error.value.code == "TWIN_SNAPSHOT_INVALID_OR_STALE"

    denied = TwinSchedulingSnapshotHttpClient(
        base_url="http://digital-twin:8082",
        credentials=_Credentials(),
        get=lambda *_args, **_kwargs: _Response(403, {}),
        clock=lambda: NOW,
    )
    with pytest.raises(TwinSnapshotReadError) as denied_error:
        denied.read_snapshot("PRIMARY")
    assert denied_error.value.code == "TWIN_SNAPSHOT_DENIED"
