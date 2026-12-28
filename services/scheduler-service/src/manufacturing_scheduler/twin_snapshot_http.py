"""Authenticated Scheduler client for the read-only Twin snapshot contract.

The adapter requests one exact resource scope and validates the returned v1
snapshot with the existing strict parser. It does not generate a schedule or
infer missing run/branch, operation-time, hold, queue, or eligibility facts.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import quote, urlsplit

import httpx
from cap_service_auth import ClientCredentialsProvider, CredentialError

from manufacturing_scheduler.observability import (
    correlation as scheduler_correlation,
)
from manufacturing_scheduler.observability import (
    record_twin_snapshot_read,
    trace_context_headers,
    traced_operation,
)
from manufacturing_scheduler.snapshot import (
    FreshnessPolicy,
    PlanningSnapshot,
    SnapshotError,
    parse_snapshot,
)

ISSUER = "http://keycloak:8080/realms/cap-platform"
TOKEN_URL = f"{ISSUER}/protocol/openid-connect/token"
CLIENT_ID = "cap-scheduler-candidate-reader"
AUDIENCE = "digital-twin-service"
READ_SCOPE = "twin:scheduling-snapshot:read"
SECRET_ENV = "CAP_SCHEDULER_TWIN_CLIENT_SECRET"


class TwinSnapshotReadError(RuntimeError):
    """A Twin snapshot is missing or cannot be trusted by the Scheduler."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class TokenSource(Protocol):
    def token(self) -> str: ...


class SchedulerTwinCredentials:
    """Client credentials pinned to the project-approved exact read grant."""

    def __init__(
        self,
        environ: Mapping[str, str] = os.environ,
        *,
        provider_factory: Callable[..., TokenSource] = ClientCredentialsProvider,
    ) -> None:
        token_url = environ.get("CAP_SCHEDULER_TWIN_TOKEN_URL", "").strip()
        client_id = environ.get("CAP_SCHEDULER_TWIN_CLIENT_ID", "").strip()
        scopes = frozenset(environ.get("CAP_SCHEDULER_TWIN_CLIENT_SCOPE", "").split())
        if (
            token_url != TOKEN_URL
            or client_id != CLIENT_ID
            or scopes != frozenset({READ_SCOPE})
            or not environ.get(SECRET_ENV, "").strip()
        ):
            raise TwinSnapshotReadError("SERVICE_IDENTITY_BINDING_INVALID")
        self._provider = provider_factory(
            token_url=token_url,
            client_id=client_id,
            scopes=scopes,
            secret_env=SECRET_ENV,
            environ=environ,
        )

    def token(self) -> str:
        try:
            value = self._provider.token()
        except CredentialError as exc:
            raise TwinSnapshotReadError("SERVICE_TOKEN_UNAVAILABLE") from exc
        if not isinstance(value, str) or not value.strip():
            raise TwinSnapshotReadError("SERVICE_TOKEN_UNAVAILABLE")
        return value


class TwinSchedulingSnapshotHttpClient:
    """Read one current snapshot through the authenticated Twin query API."""

    def __init__(
        self,
        *,
        base_url: str,
        credentials: TokenSource,
        get: Callable[..., Any] = httpx.get,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        parsed = urlsplit(base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise TwinSnapshotReadError("TWIN_ENDPOINT_INVALID")
        if not callable(get) or not callable(clock):
            raise TwinSnapshotReadError("CLIENT_CONFIGURATION_INVALID")
        self._base_url = base_url.rstrip("/")
        self._credentials = credentials
        self._get = get
        self._clock = clock

    def read_snapshot(
        self, world_id: str, *, correlation_id: str | None = None
    ) -> PlanningSnapshot:
        cid = scheduler_correlation(correlation_id)
        started = time.perf_counter()
        if (
            not isinstance(world_id, str)
            or not world_id.strip()
            or any(char.isspace() for char in world_id)
        ):
            record_twin_snapshot_read(
                correlation_id=cid,
                world_id=None,
                outcome="REJECTED",
                duration_ms=(time.perf_counter() - started) * 1000.0,
                error_code="WORLD_BINDING_INVALID",
            )
            raise TwinSnapshotReadError("WORLD_BINDING_INVALID")
        with traced_operation(
            "scheduler.twin_snapshot_read",
            correlation_id=cid,
            attributes={"world_id": world_id},
        ):
            try:
                token = self._credentials.token()
                req_headers = {
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                    "Cache-Control": "no-store",
                    **trace_context_headers(cid),
                }
                response = self._get(
                    f"{self._base_url}/internal/v1/scheduling-snapshots/"
                    f"{quote(world_id, safe='')}",
                    headers=req_headers,
                    timeout=3.0,
                )
            except TwinSnapshotReadError as exc:
                record_twin_snapshot_read(
                    correlation_id=cid,
                    world_id=world_id,
                    outcome="FAILED",
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                    error_code=exc.code,
                )
                raise
            except httpx.TimeoutException as exc:
                record_twin_snapshot_read(
                    correlation_id=cid,
                    world_id=world_id,
                    outcome="FAILED",
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                    error_code="TWIN_SNAPSHOT_TIMEOUT",
                )
                raise TwinSnapshotReadError("TWIN_SNAPSHOT_TIMEOUT") from exc
            except Exception as exc:
                record_twin_snapshot_read(
                    correlation_id=cid,
                    world_id=world_id,
                    outcome="FAILED",
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                    error_code="TWIN_SNAPSHOT_UNAVAILABLE",
                )
                raise TwinSnapshotReadError("TWIN_SNAPSHOT_UNAVAILABLE") from exc
            if response.status_code in {401, 403}:
                record_twin_snapshot_read(
                    correlation_id=cid,
                    world_id=world_id,
                    outcome="DENIED",
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                    error_code="TWIN_SNAPSHOT_DENIED",
                )
                raise TwinSnapshotReadError("TWIN_SNAPSHOT_DENIED")
            if response.status_code != 200:
                record_twin_snapshot_read(
                    correlation_id=cid,
                    world_id=world_id,
                    outcome="FAILED",
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                    error_code="TWIN_SNAPSHOT_UNAVAILABLE",
                )
                raise TwinSnapshotReadError("TWIN_SNAPSHOT_UNAVAILABLE")
            try:
                payload = response.json()
                now = self._clock()
                snapshot = parse_snapshot(
                    payload,
                    expected_world_id=world_id,
                    policy=FreshnessPolicy(now=now),
                )
            except (SnapshotError, ValueError, TypeError) as exc:
                record_twin_snapshot_read(
                    correlation_id=cid,
                    world_id=world_id,
                    outcome="FAILED",
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                    error_code="TWIN_SNAPSHOT_INVALID_OR_STALE",
                )
                raise TwinSnapshotReadError("TWIN_SNAPSHOT_INVALID_OR_STALE") from exc
        record_twin_snapshot_read(
            correlation_id=cid,
            world_id=world_id,
            outcome="SUCCEEDED",
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )
        return snapshot
