"""Authenticated transport for the versioned Core facility snapshot query."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol
from urllib.parse import quote

import httpx

from .facility_snapshot import FacilitySnapshotError

CORE_FACILITY_READ_SCOPE = "core:facility-state:read"
CORE_FACILITY_SNAPSHOT_ROUTE = "/internal/v1/facility-state-snapshots"


class CoreServiceCredentialProvider(Protocol):
    """Platform adapter that returns a token issued for the requested binding.

    The provider is configured with the exact service client and least-privilege
    scope. Core independently verifies issuer, audience, client and scope. This
    transport never accepts a caller-supplied token or permission string.
    """

    def access_token(self, *, audience: str, scope: str) -> str: ...


class CoreFacilitySnapshotHttpSource:
    """Read Core's current facility cut over authenticated internal HTTP."""

    def __init__(
        self,
        *,
        client: httpx.Client,
        credentials: CoreServiceCredentialProvider,
        core_audience: str,
        allow_private_internal_http: bool = False,
    ) -> None:
        if not isinstance(core_audience, str) or not core_audience.strip():
            raise FacilitySnapshotError("CORE_AUDIENCE_REQUIRED")
        endpoint = client.base_url
        if not endpoint.host or not (
            endpoint.scheme == "https"
            or (
                allow_private_internal_http
                and endpoint.scheme == "http"
                and endpoint.host == "demo-core"
            )
        ):
            raise FacilitySnapshotError("CORE_ENDPOINT_TRANSPORT_REJECTED")
        self._client = client
        self._credentials = credentials
        self._core_audience = core_audience

    def read_current(
        self,
        *,
        world_id: str,
        branch_id: str,
        simulation_run_id: str | None,
        correlation_id: str,
        causation_id: str | None,
        trace_id: str,
    ) -> Mapping[str, object]:
        values = (world_id, branch_id, correlation_id, trace_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise FacilitySnapshotError("CORE_QUERY_SCOPE_REQUIRED")
        if causation_id is not None and (
            not isinstance(causation_id, str) or not causation_id.strip()
        ):
            raise FacilitySnapshotError("CORE_QUERY_CAUSATION_INVALID")
        if simulation_run_id is not None and (
            not isinstance(simulation_run_id, str) or not simulation_run_id.strip()
        ):
            raise FacilitySnapshotError("CORE_QUERY_SCOPE_REQUIRED")
        token = self._credentials.access_token(
            audience=self._core_audience,
            scope=CORE_FACILITY_READ_SCOPE,
        )
        if not isinstance(token, str) or not token.strip():
            raise FacilitySnapshotError("CORE_SERVICE_CREDENTIAL_UNAVAILABLE")
        path = f"{CORE_FACILITY_SNAPSHOT_ROUTE}/{quote(world_id, safe='')}"
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Correlation-Id": correlation_id,
            "X-Trace-Id": trace_id,
        }
        if causation_id is not None:
            headers["X-Causation-Id"] = causation_id
        try:
            params = {"branch_id": branch_id, "as_of_mode": "CURRENT"}
            if simulation_run_id is not None:
                params["simulation_run_id"] = simulation_run_id
            response = self._client.get(
                path,
                params=params,
                headers=headers,
                follow_redirects=False,
            )
        except httpx.HTTPError as exc:
            raise FacilitySnapshotError("CORE_QUERY_TRANSPORT_FAILED") from exc
        if response.status_code != 200:
            raise FacilitySnapshotError("CORE_QUERY_NOT_ACCEPTED")
        try:
            document = response.json()
        except ValueError as exc:
            raise FacilitySnapshotError("CORE_QUERY_RESPONSE_INVALID") from exc
        if not isinstance(document, Mapping):
            raise FacilitySnapshotError("CORE_QUERY_RESPONSE_INVALID")
        return document
